"""Each person's own card settings (#24): groups of views (#35), what each group shows in the feed and what it pushes.

Not part of upstream HA: added by camera-card. Kept per Home Assistant user, so they follow a person
between devices; anyone signed in can read and change their own, and only their own. Pushes go to the
Home Assistant app on each of that person's phones (#33).
"""

# HA is imported inside the async functions so the self-check can run without it.
import logging
import re

STORE_KEY = "reolink_prefs"
KINDS = ("person", "vehicle", "animal", "doorbell", "motion", "sched")
PUSH_KINDS = KINDS[:-1]  # a scheduled recording isn't an event: nothing to push
# The kind each detection is, by the trigger name pushes.py and unpushed.py use
CARD_KIND = {"Person": "person", "Vehicle": "vehicle", "Animal": "animal", "Visitor": "doorbell", "Motion": "motion"}
# ... and by the kind a view lists (pushes.KINDS)
VIEW_KIND = {"person": "person", "vehicle": "vehicle", "animal": "animal", "visitor": "doorbell", "motion": "motion"}
# How often a group buzzes a phone (#34): every alert, or up to N, then quiet until it's had a lull of S seconds
PACES = {"all": None, "fewer": (5, 600), "first": (2, 1200)}
DAY = 24 * 60
MAX_GROUPS = 12
NAME_MAX = 40
KEY_MAX = 80
EVENT_ID = re.compile(r"[\w-]{1,80}\.[a-z0-9_]{1,30}")  # a box's own event (#47): view.event


def _kinds(picked, allowed) -> list[str]:
    """The camera's kinds in their order, then box events as picked."""
    picked = [str(k) for k in picked or []]
    return [k for k in allowed if k in picked] + list(dict.fromkeys(k for k in picked if EVENT_ID.fullmatch(k)))


def clean(body) -> dict:
    """The settings as stored, from what the card sent; ValueError when it isn't settings at all."""
    groups = body["groups"]
    if not isinstance(groups, list) or not 1 <= len(groups) <= MAX_GROUPS:
        raise ValueError(f"need 1 to {MAX_GROUPS} groups")
    out = []
    for g in groups:  # a view can be in several groups (#37)
        # COMPAT: remove after 2027-01-03 (cams: groups of cameras, from a card before views)
        cams = list(dict.fromkeys(map(int, g.get("cams") or [])))
        views = list(dict.fromkeys(map(str, g.get("views") or [])))
        if any(len(v) > KEY_MAX for v in views):
            raise ValueError("view name too long")
        hours = g.get("hours")  # [from, to) in minutes of the house's day; none is all day
        if hours is not None:
            hours = [int(h) for h in hours]
            if len(hours) != 2 or not all(0 <= h < DAY for h in hours) or hours[0] == hours[1]:
                raise ValueError("hours: two different times of day")
        pace = g.get("pace") or "all"
        if pace not in PACES:
            raise ValueError(f"pace: one of {', '.join(PACES)}")
        out.append({"name": str(g["name"]).strip()[:NAME_MAX] or "Cameras", "views": views,
                    "feed": _kinds(g["feed"], KINDS), "push": _kinds(g.get("push"), PUSH_KINDS)}
                   | ({"hours": hours} if hours else {}) | ({"pace": pace} if pace != "all" else {}) | ({"cams": cams} if cams else {}))
    return {"groups": out}


def in_hours(hours, minute: int | None) -> bool:
    if not hours or minute is None:
        return True
    a, b = hours
    return a <= minute < b if a < b else minute >= a or minute < b  # overnight, like 22:00-07:00


def pushing(prefs: dict, view: dict, kind: str, minute: int | None = None) -> list[tuple[int, str]]:
    """(index, pace) of each group that pushes this kind from this view ({key, channel}) at this minute of the day."""
    return [(i, g.get("pace", "all")) for i, g in enumerate((prefs or {}).get("groups") or [])
            if kind in g.get("push", []) and in_hours(g.get("hours"), minute)
            and (view["key"] in g.get("views", []) or view["channel"] in g.get("cams", []))]  # COMPAT: cams, as clean's


def wants_push(prefs: dict, view: dict, kind: str, minute: int | None = None) -> bool:
    return bool(pushing(prefs, view, kind, minute))


class Pace:
    """Each person's bursts, per group: the first few alerts, then quiet while the group stays busy."""

    def __init__(self) -> None:
        self._seen: dict[tuple[str, int], list] = {}  # (user, group): [alerts sent this burst, last detection]

    def heard(self, who: dict, now: float) -> None:
        """A detection these groups push ({user: [(group, pace)]}), sent or not: it keeps a burst going."""
        for uid, groups in who.items():
            for i, pace in groups:
                if PACES[pace]:
                    s = self._seen.setdefault((uid, i), [0, now])
                    if now - s[1] >= PACES[pace][1]:
                        s[0] = 0
                    s[1] = now

    def take(self, who: dict) -> set[str]:
        """Who gets this alert: anyone with a group not yet quiet; it counts against each of those groups."""
        out = set()
        for uid, groups in who.items():
            for i, pace in groups:
                if not PACES[pace]:
                    out.add(uid)
                elif (s := self._seen.setdefault((uid, i), [0, 0.0]))[0] < PACES[pace][0]:
                    s[0] += 1
                    out.add(uid)
        return out


def card_views(found: list[dict]) -> list[dict]:
    """The views (pushes.views) for the card, in its kinds: each can push what it covers."""
    return [{"key": e["key"], "ch": e["channel"], "name": e["title"], "kinds": [VIEW_KIND[k] for k in e["kinds"]],
             "look": e.get("look", "describe")}
            | ({"box": e["box"], "events": [{"id": v["id"], "name": v["name"], "ask": v["ask"]} for v in e["events"]]} if "box" in e else {})
            for e in found]


def _store(hass):
    from homeassistant.helpers.storage import Store

    if STORE_KEY not in hass.data:
        hass.data[STORE_KEY] = Store(hass, 1, STORE_KEY)
    return hass.data[STORE_KEY]


async def async_pushers(hass, view: dict, kind: str, at=None) -> dict[str, list[tuple[int, str]]]:
    """Who pushes this kind from this view at this time (house time; none: any), by user: their groups that do."""
    from homeassistant.util import dt as dt_util

    local = dt_util.as_local(at) if at else None
    minute = local.hour * 60 + local.minute if local else None
    users = await _store(hass).async_load() or {}
    return {uid: g for uid, p in users.items() if (g := pushing(p, view, kind, minute))}


async def async_quiet(hass, view: dict, kind: str) -> str:
    """Why a detection nobody is pushed (#24): "hours" when someone pushes it at other times, else "nobody"."""
    users = await _store(hass).async_load() or {}
    return "hours" if any(pushing(p, view, kind) for p in users.values()) else "nobody"


async def async_names(hass, uids) -> list[str]:
    """People's names, as Home Assistant has them."""
    return sorted([u.name for uid in uids if (u := await hass.auth.async_get_user(uid)) and u.name])


async def async_shown(hass, view: dict) -> set[str]:
    """Every kind anyone shows in their feed from this view."""
    users = await _store(hass).async_load() or {}
    return {k for p in users.values() for g in p.get("groups") or [] if view["key"] in g.get("views", []) for k in g.get("feed", [])}


async def async_push_targets(hass, view: dict, kind: str, at=None) -> list[str]:
    """notify services (mobile_app_*) of every phone whose owner pushes this kind from this view at this time."""
    return phones(hass, await async_pushers(hass, view, kind, at))


def phones(hass, who) -> list[str]:
    """notify services (mobile_app_*) of these users' phones."""
    from homeassistant.util import slugify

    out = []
    for entry in hass.config_entries.async_entries("mobile_app"):
        svc = f"mobile_app_{slugify(entry.data.get('device_name', ''))}"
        if entry.data.get("user_id") not in who:
            continue
        if hass.services.has_service("notify", svc):
            out.append(svc)
        else:  # a retired phone still registered, usually
            logging.getLogger(__name__).info("Push skips %s: no notify.%s", entry.data.get("device_name"), svc)
    return out


async def async_warn(hass, settings: dict, title: str, message: str) -> None:
    """A warning for whoever runs the cameras: the settings' notify service if there is one, else admins' phones."""
    if svc := settings.get("notify"):
        await hass.services.async_call("notify", svc, {"title": title, "message": message})
        return
    from homeassistant.util import slugify

    for entry in hass.config_entries.async_entries("mobile_app"):
        user = await hass.auth.async_get_user(entry.data.get("user_id") or "")
        svc = f"mobile_app_{slugify(entry.data.get('device_name', ''))}"
        if user and user.is_admin and hass.services.has_service("notify", svc):
            await hass.services.async_call("notify", svc, {"title": title, "message": message})


def async_setup_prefs(hass) -> None:
    import asyncio

    import yaml
    from aiohttp import web
    from homeassistant.components.http import HomeAssistantView

    from .const import DOMAIN
    from .pushes import camera_names, detects, views
    from .util import get_host
    from .tuning import SETTINGS_FILE

    store = _store(hass)
    lock = asyncio.Lock()

    def _alerts() -> dict:
        try:
            with open(hass.config.path(SETTINGS_FILE)) as f:
                return yaml.safe_load(f) or {}
        except FileNotFoundError:
            return {}

    class PrefsView(HomeAssistantView):
        """GET: the signed-in person's settings ({} before they save any) and the views. POST: replace them."""

        requires_auth = True
        url = "/api/reolink/prefs"
        name = "api:reolink_prefs"

        async def get(self, request: web.Request) -> web.Response:
            users = await store.async_load() or {}
            loaded = hass.config_entries.async_loaded_entries(DOMAIN)
            api = get_host(hass, loaded[0].entry_id).api if loaded else None  # one NVR, as card_api
            found, _ = views(await hass.async_add_executor_job(_alerts), camera_names(api) if api else {}, detects(api) if api else None)
            return self.json(users.get(request["hass_user"].id, {}) | {"views": card_views(found)})

        async def post(self, request: web.Request) -> web.Response:
            try:
                prefs = clean(await request.json())
            except (ValueError, KeyError, TypeError, AttributeError) as err:
                return web.Response(status=400, text=f"bad request: {err}")
            async with lock:
                users = await store.async_load() or {}
                users[request["hass_user"].id] = prefs
                await store.async_save(users)
            return self.json(prefs)

    hass.http.register_view(PrefsView())


if __name__ == "__main__":  # python3 prefs.py
    p = clean({"groups": [{"name": " Street ", "views": ["street", "street"], "feed": ["person", "bogus", "doorbell"], "push": ["doorbell", "sched"]},
                          {"name": "", "views": ["street", "yard"], "cams": [5, "5"], "feed": KINDS}]})
    assert p == {"groups": [{"name": "Street", "views": ["street"], "feed": ["person", "doorbell"], "push": ["doorbell"]},
                            {"name": "Cameras", "views": ["street", "yard"], "feed": list(KINDS), "push": [], "cams": [5]}]}, p
    for bad in ({"groups": []}, {"groups": "x"}, {}, {"groups": [{"name": "a", "cams": ["x"], "feed": []}]},
                {"groups": [{"name": "a", "views": ["x" * 99], "feed": []}]}):
        try:
            clean(bad)
        except (ValueError, KeyError, TypeError):
            continue
        raise AssertionError(bad)
    street, yard, door = {"key": "street", "channel": 5}, {"key": "yard", "channel": 1}, {"key": "doorbell", "channel": 5}
    assert wants_push(p, street, "doorbell") and not wants_push(p, street, "person")
    assert not wants_push(p, yard, "person")
    p["groups"][1]["push"] = ["person"]
    assert wants_push(p, yard, "person") and wants_push(p, street, "person"), "a view in two groups: either one's push counts"
    assert wants_push(p, door, "person"), "COMPAT: a group of cameras holds every view on them"
    assert not wants_push(p, {"key": "attic", "channel": 7}, "doorbell"), "a view in no group pushes nothing"
    assert not wants_push({}, street, "person") and not wants_push({"groups": []}, street, "person")

    # Alert hours and pace (#34)
    h = clean({"groups": [{"name": "Yard", "views": ["yard"], "feed": [], "push": ["person"], "hours": [420, 1320], "pace": "fewer"},
                          {"name": "Night", "views": ["yard"], "feed": [], "push": ["person"], "hours": ["1320", 420], "pace": "all"}]})
    assert h["groups"][0]["hours"] == [420, 1320] and h["groups"][0]["pace"] == "fewer" and "pace" not in h["groups"][1], h
    for bad in ([5, 5], [0, DAY], [1]):
        try:
            clean({"groups": [{"name": "a", "feed": [], "hours": bad}]})
        except ValueError:
            continue
        raise AssertionError(bad)
    assert pushing(h, yard, "person", 8 * 60) == [(0, "fewer")] and pushing(h, yard, "person", 23 * 60) == [(1, "all")]
    assert pushing(h, yard, "person", 7 * 60 - 1) == [(1, "all")] and pushing(h, yard, "person", 22 * 60) == [(1, "all")], "to is not included"
    assert len(pushing(h, yard, "person")) == 2, "no time given: any hour"
    pace, who = Pace(), {"me": [(0, "fewer")], "you": [(0, "all")]}
    sent = []
    for t in range(0, 300, 30):  # yardwork: through the gate every 30s
        pace.heard(who, t)
        sent.append(pace.take(who))
    assert [("me" in s) for s in sent] == [True] * 5 + [False] * 5 and all("you" in s for s in sent), sent
    pace.heard(who, 270 + 599)
    assert "me" not in pace.take(who), "a lull shorter than 10 minutes: still quiet"
    pace.heard(who, 869 + 600)
    assert "me" in pace.take(who), "after 10 quiet minutes: the next one gets through"
    two = {"me": [(0, "first"), (1, "all")]}
    assert all(pace.take(two) == {"me"} for _ in range(5)), "another of my groups without a pace still pushes it"
    assert card_views([{"key": "doorbell", "channel": 5, "title": "Front door", "kinds": ["visitor", "motion"]}]) == \
        [{"key": "doorbell", "ch": 5, "name": "Front door", "kinds": ["doorbell", "motion"], "look": "describe"}]
    ev = [{"key": "opened", "id": "mail.opened", "name": "Mailbox opened", "ask": "Mail?"}]
    mail = {"key": "mail", "channel": 5, "title": "Mail", "kinds": ["person"], "look": "describe", "box": [0, 0, 0.5, 0.5], "events": ev}
    assert card_views([mail])[0] == {"key": "mail", "ch": 5, "name": "Mail", "kinds": ["person"], "look": "describe",
                                     "box": [0, 0, 0.5, 0.5], "events": [{"id": "mail.opened", "name": "Mailbox opened", "ask": "Mail?"}]}, \
        "the card shows a box and its events (#43, #47)"
    p = clean({"groups": [{"name": "Mail", "views": ["mail"], "feed": ["mail.opened", "person", "nope", "mail.Bad"], "push": ["mail.opened"]}]})
    assert p["groups"][0]["feed"] == ["person", "mail.opened"] and p["groups"][0]["push"] == ["mail.opened"], p
    assert pushing(p, {"key": "mail", "channel": 5}, "mail.opened") == [(0, "all")]
    assert set(CARD_KIND.values()) == set(VIEW_KIND.values()) == set(PUSH_KINDS)
    print("ok")
