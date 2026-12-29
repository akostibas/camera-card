"""The card's Admin tab: Home Assistant admins read and replace /config/camera_alerts.yaml (camera-card#42).

Not part of upstream HA. The live file is the only copy that counts: a save is checked first, the old
one kept beside it, and the integration reloaded so alerts use the new settings within seconds.
"""
# HA is imported inside async_setup_admin so the self-check at the bottom runs without it.

KNOWN = {"views", "thresholds", "daily_limit", "tuning", "dashboard", "state_checks", "describer", "notify",
         "describing", "cooldown", "price_per_million", "whereabouts", "model", "sounds", "cameras"}  # COMPAT: remove "cameras" after 2027-01-03, with pushes.section
MAX_BYTES = 256_000
MONTH = 30


def _house_errors(settings: dict) -> list[str]:
    import re

    errors = []
    if "describing" in settings and not isinstance(settings["describing"], bool):
        errors.append("describing: true or false")
    for k in ("daily_limit", "cooldown"):
        v = settings.get(k, 0)
        if isinstance(v, bool) or not isinstance(v, int) or v < 0:
            errors.append(f"{k}: a whole number, 0 or more")
    v = settings.get("price_per_million", 0)
    if isinstance(v, bool) or not isinstance(v, (int, float)) or v < 0:
        errors.append("price_per_million: dollars per million tokens, 0 or more")
    parts = {"model": settings, "state_checks: model": settings.get("state_checks")}
    named = settings.get("views") or settings.get("cameras")
    parts |= {f"{k}: model": v for k, v in (named if isinstance(named, dict) else {}).items()}
    for where, part in parts.items():
        if isinstance(part, dict) and "model" in part and not re.fullmatch(r"gemini-decision-[\w.-]+", str(part["model"])):
            errors.append(f"{where}: one of Gemini's decision models, like gemini-decision-2")
    return errors


def set_house(text: str, values: dict) -> str:
    """The settings with these top-level lines changed (or added), keeping each line's comment and the rest as written."""
    import json
    import re

    for k, v in values.items():
        line = f"{k}: {json.dumps(v)}"
        pat = re.compile(rf"^{re.escape(k)}:[^\n#]*?(\s+#.*)?$", re.M)
        text, n = pat.subn(lambda m: line + (m.group(1) or ""), text, count=1)
        if not n:
            text = text.rstrip("\n") + f"\n{line}\n"
    return text


def usage(days: dict, today: str, price: float) -> dict:
    """Yesterday's and today's paid calls and their cost, a call's average cost, and a month at the pace of whole
    days: not today, nor the first day counted, which began whenever counting did. days: date -> {calls, tokens}."""
    from datetime import date, timedelta

    def day(d):
        x = days.get(d)
        return {**x, "cost": x["tokens"] * price / 1e6} if x else None

    calls = sum(x["calls"] for x in days.values())
    whole = sorted(d for d in days if d < today)[1:][-MONTH:]
    month = sum(days[d]["tokens"] for d in whole) / len(whole) * MONTH * price / 1e6 if whole else None
    return {"days": len(whole), "month": month,
            "yesterday": day((date.fromisoformat(today) - timedelta(days=1)).isoformat()), "today": day(today),
            "each": sum(x["tokens"] for x in days.values()) / calls * price / 1e6 if calls else None}


def check(text: str, names: dict | None = None, able: dict | None = None) -> list[str]:
    """What's wrong with these settings, in words for the admin; [] when they can be saved."""
    import yaml

    try:
        from .pushes import views
        from .sounds import errors as sound_errors
        from .tuning import errors as tuning_errors
        from .whereabouts import errors as whereabouts_errors
    except ImportError:  # run as a script, for the self-check
        from pushes import views
        from sounds import errors as sound_errors
        from tuning import errors as tuning_errors
        from whereabouts import errors as whereabouts_errors

    if len(text.encode()) > MAX_BYTES:
        return [f"too long: settings are at most {MAX_BYTES // 1000} kB"]
    try:
        settings = yaml.safe_load(text)
    except yaml.YAMLError as err:
        mark = getattr(err, "problem_mark", None)
        where = f"line {mark.line + 1}: " if mark else ""
        return [f"{where}not valid YAML: {getattr(err, 'problem', None) or err}"]
    if not isinstance(settings, dict):
        return ["the settings are a list of sections, like views: and thresholds:"]
    errors = [f"{k}: not a section these settings have (typo?)" for k in settings if k not in KNOWN]
    if not isinstance(settings.get("thresholds"), dict):
        errors.append("thresholds: needed, as the describer reads them")
    if not settings.get("views") and not settings.get("cameras"):
        errors.append("views: needed, or no camera alerts anyone")
    errors += _house_errors(settings)
    try:
        errors += views(settings, names, able)[1]
    except (AttributeError, TypeError, ValueError) as err:
        errors.append(f"views: {err}")
    kept = {f for v in (settings.get("views") or settings.get("cameras") or {}).values()
            for f in ((v or {}).get("state") or {}).get("facts") or {}}
    errors += whereabouts_errors(settings, kept)
    errors += tuning_errors(settings.get("tuning"), names)
    errors += sound_errors(settings, names)
    return errors


def async_setup_admin(hass) -> None:
    import asyncio
    import json
    import os
    import shutil
    import tempfile
    from pathlib import Path

    from aiohttp import web
    from homeassistant.components.http import HomeAssistantView

    from .const import DOMAIN
    from homeassistant.util import dt as dt_util

    from .pushes import HOUSE, camera_names, detects
    from .tuning import SETTINGS_FILE
    from .util import get_host

    path = Path(hass.config.path(SETTINGS_FILE))
    lock = asyncio.Lock()

    def _read() -> str:
        try:
            return path.read_text()
        except FileNotFoundError:
            return ""

    def _write(text: str) -> None:
        # Atomic, with the file's own owner and mode; the old one stays as .prev for a quick undo
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".camera_alerts.")
        with os.fdopen(fd, "w") as f:
            f.write(text)
        if path.exists():
            shutil.copymode(path, tmp)
            shutil.copy2(path, path.with_suffix(".yaml.prev"))
        os.replace(tmp, path)

    class AdminView(HomeAssistantView):
        """GET: the alert settings as text. POST {text}: check them, save, reload. Admins only."""

        requires_auth = True
        url = "/api/reolink/alert-settings"
        name = "api:reolink_alert_settings"

        async def get(self, request: web.Request) -> web.Response:
            if not request["hass_user"].is_admin:
                return web.Response(status=403, text="admins only")
            return self.json({"text": await hass.async_add_executor_job(_read)})

        async def post(self, request: web.Request) -> web.Response:
            if not request["hass_user"].is_admin:
                return web.Response(status=403, text="admins only")
            try:
                text = (await request.json())["text"]
                assert isinstance(text, str)
            except (ValueError, KeyError, TypeError, AssertionError):
                return web.Response(status=400, text="bad request: send {text}")
            return await _save(text)

    async def _save(text: str) -> web.Response:
        loaded = hass.config_entries.async_loaded_entries(DOMAIN)
        api = get_host(hass, loaded[0].entry_id).api if loaded else None  # one NVR, as card_api
        errors = check(text, camera_names(api) if api else None, detects(api) if api else None)
        if errors:
            return web.json_response({"errors": errors}, status=400)
        async with lock:
            await hass.async_add_executor_job(_write, text)
        for entry in loaded:  # alerts and state checks read the settings when they start
            hass.config_entries.async_schedule_reload(entry.entry_id)
        return web.json_response({"saved": True})

    def _json(suffix: str) -> dict:
        try:
            return json.loads(Path(str(path) + suffix).read_text())
        except (FileNotFoundError, ValueError):
            return {}

    def _describing() -> dict:
        import yaml

        try:
            settings = yaml.safe_load(_read()) or {}
        except yaml.YAMLError:
            settings = {}
        house = {k: settings.get(k, v) for k, v in HOUSE.items()}
        today = dt_util.now().date().isoformat()
        count = _json(".count")
        return {**house, "today": sum(count.get("by", {}).values()) if count.get("day") == today else 0,
                "usage": usage(_json(".usage"), today, house["price_per_million"])}

    class DescribingView(HomeAssistantView):
        """The Describing tab (#46). GET: the switch, caps, price and last month's use. POST: any of those. Admins only."""

        requires_auth = True
        url = "/api/reolink/describing"
        name = "api:reolink_describing"

        async def get(self, request: web.Request) -> web.Response:
            if not request["hass_user"].is_admin:
                return web.Response(status=403, text="admins only")
            return self.json(await hass.async_add_executor_job(_describing))

        async def post(self, request: web.Request) -> web.Response:
            if not request["hass_user"].is_admin:
                return web.Response(status=403, text="admins only")
            try:
                values = {k: v for k, v in (await request.json()).items() if k in HOUSE}
            except (ValueError, AttributeError):
                return web.Response(status=400, text="bad request: send {describing, daily_limit, cooldown, price_per_million}")
            return await _save(set_house(await hass.async_add_executor_job(_read), values))

    hass.http.register_view(AdminView())
    hass.http.register_view(DescribingView())


if __name__ == "__main__":  # python3 admin.py
    from pathlib import Path

    example = (Path(__file__).parents[2] / "alerts/example.yaml").read_text()
    names = {"doorbell": 5, "garage": 0, "side yard": 3, "crawl space": 2}
    assert check(example, names) == [], check(example, names)
    assert check(example.replace("Side Yard: {person: 8}", "Porch: {person: 8}"), names) == ["tuning: no camera called Porch"]
    assert check("views: [", names)[0].startswith("line 1: not valid YAML"), check("views: [", names)
    assert check("- a\n- b") == ["the settings are a list of sections, like views: and thresholds:"]
    errs = check(example.replace("views:", "veiws:", 1), names)
    assert "veiws: not a section these settings have (typo?)" in errs and "views: needed, or no camera alerts anyone" in errs, errs
    errs = check(example + "\n  porch: {camera: Garage, watch: [visitor]}\n", names, {0: {"person", "motion"}, 5: {"visitor"}})
    assert any("porch: its camera can't detect visitor" in e for e in errs), errs
    errs = check(example.replace("    tone: 120", "    tone: low\n    pitch: 120"), names)
    assert errs == ["sounds: sump_pump: pitch isn't a setting here (typo?)", "sounds: sump_pump: tone is a number from 40 to 7000"], errs
    assert check("x" * (MAX_BYTES + 1))[0].startswith("too long")
    errs = check(example + "\ndescribing: maybe\ncooldown: -1\nprice_per_million: free\n", names)
    assert errs == ["describing: true or false", "cooldown: a whole number, 0 or more",
                    "price_per_million: dollars per million tokens, 0 or more"], errs

    errs = check(example.replace("model: gemini-decision-2", "model: gemini-4-neon").replace("model: gemini-decision-1", "model:")
                 + "\n  porch: {camera: Garage, model: jev-1.16.0}\n", names)
    assert errs == [f"{w}: one of Gemini's decision models, like gemini-decision-2" for w in ("model", "state_checks: model", "porch: model")], errs

    # the Describing tab changes only its own lines, keeping their comments
    text = "daily_limit: 500  # all cameras\nstate_checks:\n  daily_limit: 400\nviews:\n  a: {cooldown: 0}\n"
    out = set_house(text, {"daily_limit": 200, "describing": False, "price_per_million": 0.1})
    assert out == ("daily_limit: 200  # all cameras\nstate_checks:\n  daily_limit: 400\nviews:\n  a: {cooldown: 0}\n"
                   "describing: false\nprice_per_million: 0.1\n"), out
    assert set_house(out, {"describing": True}).count("describing: true") == 1
    assert check(set_house(example, {"describing": False, "cooldown": 30}), names) == []

    # what yesterday and today cost, and one call on average
    days = {"2026-10-01": {"calls": 9, "tokens": 9_000_000}, "2026-12-03": {"calls": 10, "tokens": 300_000},
            "2026-12-04": {"calls": 2, "tokens": 100_000}}
    u = usage(days, "2026-12-04", 0.10)
    assert u["yesterday"] == {"calls": 10, "tokens": 300_000, "cost": 0.03} and u["today"]["cost"] == 0.01, u
    assert abs(u["each"] - 9_400_000 / 21 * 0.10 / 1e6) < 1e-12, u
    assert u["days"] == 1 and abs(u["month"] - 0.9) < 1e-9, u  # only Dec 3: Oct 1 was the first day counted
    assert usage({}, "2026-12-04", 0.10) == {"days": 0, "month": None, "yesterday": None, "today": None, "each": None}
    print("ok")
