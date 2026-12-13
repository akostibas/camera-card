"""Auto-tune: each camera keeps its people, car and animal sensitivity where Gemini finds few false alarms.

Not part of upstream HA: added by camera-card (#3, standing since #19). Each camera kind has a `budget` of
false alarms a month; ones within `burst` minutes of the last count once. They fill a bucket that drains at
the budget's pace: past half a month's budget, sensitivity steps down `step` (not below `floor`). `quiet`
days since the last change with fewer false alarms than the budget's pace for them steps it up (to 100).
It never finishes. Detections nobody is alerted to cost an extra Gemini call each, so those get at most `cap`
a day in all and `cap_each` per camera kind; uncalled ones count as nothing. Settings: `tuning:` in
/config/camera_alerts.yaml, with `cameras: {Name: {person: 8}}` for budgets of their own, `off` for none,
or {budget, floor} for a floor of its own. Motion (#63) is tuned only on a camera whose budgets name it: only
a view with `every_motion` has its motion judged. A motion as the camera turns day or night is never counted.
"""
from datetime import datetime, timedelta

# HA is imported inside async_setup_tuning so the self-check at the bottom runs without it.

MODES = ("person", "vehicle", "animal", "motion")
SEEN = ("person", "vehicle", "animal")  # what Gemini is asked it saw
DEFAULTS = {"budget": 4, "step": 5, "floor": 30, "quiet": 7, "burst": 15, "cap": 60, "cap_each": 10}
SETTINGS_FILE = "camera_alerts.yaml"
STORE_KEY = "reolink_tuning"
AI_TYPE = {"person": "people", "vehicle": "vehicle", "animal": "dog_cat"}  # reolink_aio's names
CALLS = "_calls"  # state key for the day's extra Gemini calls, all cameras
MONTH = 30


def _t(s: str) -> datetime:
    return datetime.fromisoformat(s)


def errors(cfg, names: dict | None = None) -> list[str]:
    """What's wrong with the `tuning:` section, for the admin. names: lower-cased camera name -> channel."""
    if cfg is None:
        return []
    if not isinstance(cfg, dict):
        return ["tuning: a section of settings, like budget: 4"]
    out = []
    for k, v in cfg.items():
        if k == "cameras":
            continue
        if k not in DEFAULTS:
            out.append(f"tuning: {k} is not a tuning setting (typo, or from before tuning was standing?)")
        elif k != "budget" and (isinstance(v, bool) or not isinstance(v, int) or v < 0):
            out.append(f"tuning: {k} is a whole number, 0 or more")
    bad = lambda v: v is not False and (isinstance(v, bool) or not isinstance(v, (int, float)) or v <= 0)  # noqa: E731
    if "budget" in cfg and bad(cfg["budget"]):
        out.append("tuning: budget is false alarms a month (more than 0), or off")
    cams = cfg.get("cameras") or {}
    if not isinstance(cams, dict):
        return out + ["tuning: cameras is each camera's own budgets, like Backyard: {person: 8}"]
    for cam, b in cams.items():
        if names is not None and str(cam).strip().lower() not in names:
            out.append(f"tuning: no camera called {cam}")
        own = lambda v: isinstance(v, dict) and set(v) <= {"budget", "floor"} and not bad(v.get("budget", 1)) and (  # noqa: E731
            isinstance(v.get("floor", 0), int) and not isinstance(v.get("floor"), bool) and 0 <= v.get("floor", 0) <= 100)
        if not isinstance(b, dict) or any(k not in MODES or (bad(v) and not own(v)) for k, v in b.items()):
            out.append(f"tuning: {cam} is budgets for person, vehicle, animal or motion, like {{person: 8}}, "
                       "{motion: {budget: 10, floor: 70}}, or off")
    return out


def settings(cfg: dict, camera: str, mode: str) -> dict | None:
    """This camera kind's settings, or None when it isn't tuned (budget off)."""
    s = {**DEFAULTS, **{k: v for k, v in cfg.items() if k in DEFAULTS}}
    own = {str(k).strip().lower(): v for k, v in (cfg.get("cameras") or {}).items()}
    mine = (own.get(str(camera).strip().lower()) or {})
    if mode == "motion" and mode not in mine:
        return None
    b = mine.get(mode, s["budget"])
    s |= b if isinstance(b, dict) else {"budget": b}
    return s if s["budget"] else None


def _m(state: dict, ch: int, mode: str, now: str) -> dict:
    return state.setdefault(str(ch), {}).setdefault(mode, {
        "bucket": 0.0, "at": now, "incident": None, "changed": now, "seen": 0, "month": [now[:7], 0],
        "calls": [now[:10], 0], "real": 0, "empty": 0, "since": now, "last": None})


def _leak(m: dict, s: dict, now: str) -> None:
    days = (_t(now) - _t(m["at"])).total_seconds() / 86400
    m["bucket"], m["at"] = max(0.0, m["bucket"] - days * s["budget"] / MONTH), now


def judge(state: dict, ch: int, mode: str, s: dict, now: str) -> bool:
    """Whether to spend a Gemini call on a detection nobody is alerted to; counts it if so."""
    m = _m(state, ch, mode, now)
    if m["incident"] and _t(now) - _t(m["incident"]) < timedelta(minutes=s["burst"]):
        return False  # part of an incident already counted
    day = now[:10]
    total = state.setdefault(CALLS, [day, 0])
    if total[0] != day:
        total[:] = [day, 0]
    if m["calls"][0] != day:
        m["calls"] = [day, 0]
    if total[1] >= s["cap"] or m["calls"][1] >= s["cap_each"]:
        return False
    total[1] += 1
    m["calls"][1] += 1
    return True


def _change(m: dict, now: str, was: int, to: int, why: str) -> int:
    m.update(changed=now, seen=0, bucket=0.0, last={"at": now, "from": was, "to": to, "why": why})
    return to


def record(state: dict, ch: int, mode: str, verdict: str | None, s: dict, now: str, cur: int) -> int | None:
    """Count one detection's verdict ('real', 'false', anything else unsure); the percent to set, if it changes.

    cur: the camera's sensitivity now, which someone may have set by hand."""
    m = _m(state, ch, mode, now)
    _leak(m, s, now)
    if verdict == "real":
        m["real"] += 1
    if verdict != "false":
        return None
    m["empty"] += 1
    if m["incident"] and _t(now) - _t(m["incident"]) < timedelta(minutes=s["burst"]):
        return None
    m["incident"] = now
    m["seen"] += 1
    if m["month"][0] != now[:7]:
        m["month"] = [now[:7], 0]
    m["month"][1] += 1
    m["bucket"] += 1
    if m["bucket"] <= s["budget"] / 2 or cur <= s["floor"]:
        return None
    return _change(m, now, cur, max(s["floor"], cur - s["step"]), "over")


def rise(state: dict, ch: int, mode: str, s: dict, now: str, cur: int) -> int | None:
    """Hourly: the percent to set if it has been `quiet` days under the budget's pace since the last change."""
    m = _m(state, ch, mode, now)
    _leak(m, s, now)
    days = (_t(now) - _t(m["changed"])).total_seconds() / 86400
    if cur >= 100 or days < s["quiet"] or m["seen"] >= s["budget"] * days / MONTH:
        return None
    return _change(m, now, cur, min(100, cur + s["step"]), "quiet")


def month(m: dict, now: str) -> int:
    """False alarms counted this calendar month."""
    return m["month"][1] if m["month"][0] == now[:7] else 0


def verdict_for(mode: str, seen: dict) -> str | None:
    """'real', 'false' or None from what Gemini saw: {'person'|'vehicle'|'animal': 'yes'|'no'|None}.
    A motion is real if anything was seen, false only if Gemini is sure of nothing at all."""
    if mode == "motion":
        got = [seen.get(k) for k in SEEN]
        return "real" if "yes" in got else "false" if all(v == "no" for v in got) else None
    return {"yes": "real", "no": "false"}.get(seen.get(mode))


def async_setup_tuning(hass) -> None:
    import asyncio
    import logging

    import probatio
    import yaml
    from aiohttp import web

    from homeassistant.components.http import HomeAssistantView
    from homeassistant.core import SupportsResponse
    from homeassistant.helpers import config_validation as cv
    from homeassistant.helpers.event import async_track_time_interval
    from homeassistant.helpers.storage import Store
    from homeassistant.util import dt as dt_util

    from .const import DOMAIN
    from .util import get_host

    log = logging.getLogger(__name__)
    store = Store(hass, 1, STORE_KEY)
    lock = asyncio.Lock()
    state: dict = {}
    loaded = False

    async def _state() -> dict:
        nonlocal state, loaded
        if not loaded:
            state, loaded = (await store.async_load()) or {}, True
            for ch, modes in state.items():  # COMPAT: remove after 2027-01-12 (one-time Auto-Tune, before #19)
                if ch != CALLS:
                    state[ch] = {k: m for k, m in modes.items() if k in MODES and "changed" in m}
        return state

    def _host():
        entries = hass.config_entries.async_loaded_entries(DOMAIN)
        if not entries:
            raise web.HTTPServiceUnavailable(text="Reolink integration not loaded")
        return get_host(hass, entries[0].entry_id)  # one NVR, as card_api

    def _supported(api, ch: int, mode: str) -> bool:
        if mode == "motion":
            return api.supported(ch, "md_sensitivity")
        return api.supported(ch, "ai_sensitivity") and api.ai_supported(ch, AI_TYPE[mode])

    def _current(api, ch: int, mode: str) -> int:  # motion's 1-50 as a percent, so step and floor read the same
        return api.md_sensitivity(ch) * 2 if mode == "motion" else api.ai_sensitivity(ch, AI_TYPE[mode])

    async def _set(api, ch: int, mode: str, pct: int, why: str) -> None:
        try:
            if mode == "motion":
                await api.set_md_sensitivity(ch, max(1, round(pct / 2)))
            else:
                await api.set_ai_sensitivity(ch, int(pct), AI_TYPE[mode])
            log.info("Tuning %s %s: sensitivity now %s%% (%s)", api.camera_name(ch), mode, pct, why)
        except Exception as err:  # noqa: BLE001 - the next change retries
            log.warning("Tuning %s %s: could not set %s%%: %s", api.camera_name(ch), mode, pct, err)

    def _read_cfg() -> dict:
        try:
            with open(hass.config.path(SETTINGS_FILE)) as f:
                return (yaml.safe_load(f) or {}).get("tuning") or {}
        except FileNotFoundError:
            return {}

    async def _cfg() -> dict:
        return await hass.async_add_executor_job(_read_cfg)

    def _now() -> str:
        return dt_util.now().isoformat(timespec="seconds")

    async def _async_verdict(call):
        """Before describing (`judge` for detections nobody is alerted to) and after, with what Gemini saw."""
        ch, mode = call.data["channel"], call.data["trigger"].lower()
        mode = {"pet": "animal"}.get(mode, mode)
        seen = {k: v if (v := call.data.get(k)) in ("yes", "no") else None for k in SEEN}
        try:
            api = _host().api
        except web.HTTPServiceUnavailable:
            return {"tuned": False, "judge": False}
        s = settings(await _cfg(), api.camera_name(ch), mode) if mode in MODES and _supported(api, ch, mode) else None
        pct, spend = None, False
        if s:
            async with lock:
                st = await _state()
                if any(seen.values()):
                    verdict = verdict_for(mode, seen)
                    if verdict == "false" and call.data.get("flip"):
                        verdict = None  # the camera turning day or night: known, not the camera's mistake (#63)
                    pct = record(st, ch, mode, verdict, s, _now(), _current(api, ch, mode))
                elif call.data.get("judge"):
                    spend = judge(st, ch, mode, s, _now())
                await store.async_save(st)
        if pct is not None:
            await _set(api, ch, mode, pct, "false alarms over budget")
        # tuned: this camera kind is tuned, so a verdict is wanted; judge: worth a Gemini call
        return {"tuned": bool(s), "judge": spend}

    hass.services.async_register(
        DOMAIN,
        "tuning_verdict",
        _async_verdict,
        schema=probatio.Schema({
            probatio.Required("channel"): cv.positive_int,
            probatio.Required("trigger"): cv.string,
            probatio.Optional("judge"): cv.boolean,
            probatio.Optional("flip"): cv.boolean,
            probatio.Optional("person"): cv.string,
            probatio.Optional("vehicle"): cv.string,
            probatio.Optional("animal"): cv.string,
        }),
        supports_response=SupportsResponse.ONLY,
    )

    async def _rise(_now_dt=None) -> None:
        try:
            api = _host().api
        except web.HTTPServiceUnavailable:
            return
        cfg, ups = await _cfg(), []
        async with lock:
            st = await _state()
            for ch in api.channels:
                for mode in MODES:
                    if _supported(api, ch, mode) and (s := settings(cfg, api.camera_name(ch), mode)):
                        if (pct := rise(st, ch, mode, s, _now(), _current(api, ch, mode))) is not None:
                            ups.append((ch, mode, pct))
            await store.async_save(st)
        for ch, mode, pct in ups:
            await _set(api, ch, mode, pct, "a quiet stretch under budget")

    async_track_time_interval(hass, _rise, timedelta(hours=1))

    class TuningView(HomeAssistantView):
        """GET: each camera kind's sensitivity, budget and false alarms this month. Admins only."""

        requires_auth = True
        url = "/api/reolink/tuning"
        name = "api:reolink_tuning"

        async def get(self, request: web.Request) -> web.Response:
            if not request["hass_user"].is_admin:
                raise web.HTTPForbidden(text="admins only")
            api, cfg, now = _host().api, await _cfg(), _now()
            st = await _state()
            cams = []
            for ch in api.channels:
                modes = {}
                for mode in MODES:
                    if not _supported(api, ch, mode):
                        continue
                    s = settings(cfg, api.camera_name(ch), mode)
                    m = st.get(str(ch), {}).get(mode)
                    modes[mode] = {"now": _current(api, ch, mode), "budget": s["budget"] if s else None,
                                   "month": month(m, now) if m else 0, "last": m and m["last"]}
                if modes:
                    cams.append({"ch": ch, "name": api.camera_name(ch), "modes": modes})
            return self.json({"cameras": cams})

    hass.http.register_view(TuningView())


if __name__ == "__main__":  # python3 tuning.py
    T = "2026-12-{}:00-08:00"
    s = settings({}, "Gate", "person")
    st: dict = {}
    assert record(st, 3, "person", "false", s, T.format("01T09:10"), 90) is None, "one incident: under budget"
    assert record(st, 3, "person", "false", s, T.format("01T09:20"), 90) is None, "same burst: not counted"
    assert st["3"]["person"]["seen"] == 1 and st["3"]["person"]["empty"] == 2
    assert record(st, 3, "person", None, s, T.format("01T09:30"), 90) is None, "unsure counts for nothing"
    assert record(st, 3, "person", "false", s, T.format("01T10:00"), 90) is None, "two: half a month's budget"
    assert record(st, 3, "person", "false", s, T.format("01T11:00"), 90) == 85, "three in a morning: down"
    assert st["3"]["person"]["last"]["why"] == "over" and st["3"]["person"]["bucket"] == 0
    assert month(st["3"]["person"], T.format("02T00:00")) == 3 and month(st["3"]["person"], "2027-01-01T00:00:00-08:00") == 0
    assert record(st, 3, "person", "real", s, T.format("01T12:00"), 85) is None and st["3"]["person"]["real"] == 1

    # up: a quiet week since the last change, under the budget's pace; never past 100
    assert rise(st, 3, "person", s, T.format("08T10:00"), 85) is None, "not a week yet"
    assert rise(st, 3, "person", s, T.format("08T11:01"), 85) == 90
    assert rise(st, 3, "person", s, T.format("16T12:00"), 90) == 95
    assert rise(st, 3, "person", s, T.format("31T12:00"), 100) is None, "already at the top"
    # a trickle at the budget's pace doesn't step down, and holds it where it is
    st = {}
    for d in ("01", "08", "15", "22", "29"):
        assert record(st, 1, "person", "false", s, T.format(f"{d}T03:00"), 70) is None
        assert rise(st, 1, "person", s, T.format(f"{d}T02:00"), 70) is None or d == "08"
    # hand-set below the floor: nothing steps it lower
    assert [record(st, 2, "animal", "false", s, T.format(f"0{i}T00:00"), 30) for i in (1, 2, 3, 4)] == [None] * 4

    # motion (#63): only where named, judged on anything seen, with a floor of its own
    cfg = {"cameras": {"Attic": {"motion": {"budget": 10, "floor": 70}}}}
    assert settings(cfg, "Garage", "motion") is None and settings(cfg, "attic", "motion") | {} == {**DEFAULTS, "budget": 10, "floor": 70}
    assert verdict_for("motion", {"person": "no", "vehicle": "no", "animal": "yes"}) == "real"
    assert verdict_for("motion", {"person": "no", "vehicle": "no", "animal": "no"}) == "false"
    assert verdict_for("motion", {"person": "no", "vehicle": None, "animal": "no"}) is None
    s70, st = {**settings(cfg, "attic", "motion"), "budget": 2}, {}
    assert [record(st, 4, "motion", "false", s70, T.format(f"0{i}T00:00"), 74) for i in (1, 2)] == [None, 70]
    assert record(st, 4, "motion", "false", s70, T.format("04T00:00"), 70) is None, "at its own floor"
    assert errors(cfg, {"attic": 4}) == [] and errors({"cameras": {"Attic": {"motion": {"floor": 200}}}}, {"attic": 4})

    # budgets of their own, and off
    cfg = {"budget": 4, "cameras": {"Backyard": {"person": 8}, "crawl space": {"animal": 10}, "Doorbell": {"vehicle": False}}}
    assert settings(cfg, "backyard", "person")["budget"] == 8 and settings(cfg, "Backyard", "animal")["budget"] == 4
    assert settings(cfg, "Crawl Space", "animal")["budget"] == 10 and settings(cfg, "Doorbell", "vehicle") is None
    names = {"backyard": 1, "crawl space": 2, "doorbell": 5}
    assert errors(cfg, names) == [], errors(cfg, names)
    assert errors({"start": 100, "budget": 0, "cameras": {"Porch": {"cars": 2}}}, names) == [
        "tuning: start is not a tuning setting (typo, or from before tuning was standing?)",
        "tuning: budget is false alarms a month (more than 0), or off",
        "tuning: no camera called Porch",
        "tuning: Porch is budgets for person, vehicle, animal or motion, like {person: 8}, {motion: {budget: 10, floor: 70}}, or off"]

    # extra calls: capped per kind and in all; none inside a burst
    st, s2 = {}, settings({"cap_each": 2}, "Doorbell", "vehicle")
    assert [judge(st, 5, "vehicle", s2, T.format(f"01T09:0{i}")) for i in (1, 2, 3)] == [True, True, False]
    assert judge(st, 5, "vehicle", s2, T.format("02T08:00")), "a new day"
    record(st, 5, "vehicle", "false", s2, T.format("02T08:00"), 70)
    assert not judge(st, 5, "vehicle", s2, T.format("02T08:05")), "inside a burst: no call"

    assert verdict_for("person", {"person": "yes"}) == "real"
    assert verdict_for("person", {"person": "no", "vehicle": "yes"}) == "false"
    assert verdict_for("animal", {"person": "yes"}) is None
    print("ok")
