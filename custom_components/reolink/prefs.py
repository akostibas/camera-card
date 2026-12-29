"""Each person's own card settings (#24): groups of views (#35), what each group shows in the feed and what it pushes.

Not part of upstream HA: added by camera-card. Kept per Home Assistant user, so they follow a person
between devices; anyone signed in can read and change their own, and only their own. Pushes go to the
Home Assistant app on each of that person's phones (#33).
"""

# HA is imported inside the async functions so the self-check can run without it.
import logging
import re
from typing import NamedTuple

STORE_KEY = "reolink_prefs"
KINDS = ("person", "vehicle", "animal", "doorbell", "motion", "sched")
PUSH_KINDS = KINDS[:-1]  # a scheduled recording isn't an event: nothing to push
# The kind each detection is, by the trigger name pushes.py and unpushed.py use
CARD_KIND = {"Person": "person", "Vehicle": "vehicle", "Animal": "animal", "Visitor": "doorbell", "Motion": "motion"}
# ... and by the kind a view lists (pushes.KINDS)
VIEW_KIND = {"person": "person", "vehicle": "vehicle", "animal": "animal", "visitor": "doorbell", "motion": "motion"}
# How often a group buzzes a phone (#34): every alert, or up to N, then quiet until it's had a lull of S seconds
PACES = {"all": None, "fewer": (5, 600), "first": (2, 1200)}
# How hard a group's alerts reach a phone (#59), least first; a doorbell ring has its own, so muting it is on purpose
LEVELS = ("quiet", "normal", "urgent", "critical")
LEVEL, RING = "normal", "critical"
DAY = 24 * 60
WEEK = list(range(7))  # Monday is 0
MAX_WHEN = 7
MAX_GROUPS = 12
NAME_MAX = 40
KEY_MAX = 80
EVENT_ID = re.compile(r"[\w-]{1,80}\.[a-z0-9_]{1,30}")  # a box's own event (#47): view.event


class Push(NamedTuple):
    """A group of someone's that pushes a detection."""

    group: int
    pace: str = "all"
    level: str = LEVEL


def _kinds(picked, allowed) -> list[str]:
    """The camera's kinds in their order, then box events as picked."""
    picked = [str(k) for k in picked or []]
    return [k for k in allowed if k in picked] + list(dict.fromkeys(k for k in picked if EVENT_ID.fullmatch(k)))


def _when(rows) -> list[dict]:
    """The schedule's lines as stored, {days, hours?: [from, to) in minutes}; none is any time."""
    if not rows:
        return []
    if len(rows) > MAX_WHEN:
        raise ValueError(f"when: at most {MAX_WHEN} lines")
    out = []
    for row in rows:
        days = sorted({int(d) for d in row["days"]})
        if not days or not set(days) <= set(WEEK):
            raise ValueError("when: days from 0 to 6")
        hours = row.get("hours")  # none is all day
        if hours is not None:
            hours = [int(h) for h in hours]
            if len(hours) != 2 or not all(0 <= h < DAY for h in hours) or hours[0] == hours[1]:
                raise ValueError("hours: two different times of day")
        out.append({"days": days} | ({"hours": hours} if hours else {}))
    return out


# COMPAT: remove after 2027-01-06 (a group's one `hours`, saved before days): also async_upgrade and its call
def upgrade(group: dict) -> dict:
    if not group.get("hours"):
        return group
    return {k: v for k, v in group.items() if k != "hours"} | {"when": [{"days": WEEK, "hours": group["hours"]}]}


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
        when = _when(upgrade(g).get("when"))
        pace = g.get("pace") or "all"
        if pace not in PACES:
            raise ValueError(f"pace: one of {', '.join(PACES)}")
        loud = {k: g.get(k) or usual for k, usual in (("level", LEVEL), ("ring", RING))}
        if not set(loud.values()) <= set(LEVELS):
            raise ValueError(f"level and ring: one of {', '.join(LEVELS)}")
        loud = {k: v for k, v in loud.items() if v != {"level": LEVEL, "ring": RING}[k]}
        silence = _kinds(g.get("silence"), ())
        # kept only when true: false alarms are silenced unless a group asks for them (#78)
        falses = {"false_alarms": True} if g.get("false_alarms") is True else {}
        out.append({"name": str(g["name"]).strip()[:NAME_MAX] or "Cameras", "views": views,
                    "feed": _kinds(g["feed"], KINDS), "push": _kinds(g.get("push"), PUSH_KINDS)}
                   | ({"silence": silence} if silence else {}) | falses | ({"when": when} if when else {}) | ({"pace": pace} if pace != "all" else {}) | loud
                   | ({"cams": cams} if cams else {}))
    return {"groups": out}


def in_when(rows, at) -> bool:
    """Whether a schedule allows this house time; an overnight line belongs to the day it starts."""
    if not rows or at is None:
        return True
    day, minute = at.weekday(), at.hour * 60 + at.minute
    for row in rows:
        a, b = row.get("hours") or (0, DAY)
        if a < b:
            if day in row["days"] and a <= minute < b:
                return True
        elif (day in row["days"] and minute >= a) or ((day - 1) % 7 in row["days"] and minute < b):
            return True
    return False


def pushing(prefs: dict, view: dict, kind: str, at=None) -> list[Push]:
    """Each group that pushes this kind from this view ({key, channel}) at this house time."""
    level = ("ring", RING) if kind == "doorbell" else ("level", LEVEL)
    return [Push(i, g.get("pace", "all"), g.get(*level)) for i, g in enumerate((prefs or {}).get("groups") or [])
            if kind in g.get("push", []) and in_when(upgrade(g).get("when"), at)
            and (view["key"] in g.get("views", []) or view["channel"] in g.get("cams", []))]  # COMPAT: cams, as clean's


def silencing(prefs: dict, view: dict, event: str) -> set[int]:
    """Each group holding this view that silences this event (a bug): a sure yes takes it out of the group's kind."""
    return {i for i, g in enumerate((prefs or {}).get("groups") or [])
            if event in g.get("silence", []) and view["key"] in g.get("views", [])}


def no_false_alarms(prefs: dict) -> set[int]:
    """Each group that isn't pushed what the AI is sure was nothing (#78): all but those that ask for it."""
    return {i for i, g in enumerate((prefs or {}).get("groups") or []) if not g.get("false_alarms")}


def unsilenced(who: dict, hush: dict) -> dict:
    """who ({user: [Push]}) without the groups hush ({user: groups}) silences."""
    return {u: k for u, gs in who.items() if (k := [x for x in gs if x.group not in hush.get(u, ())])}


def loudest(levels) -> str:
    return max(levels, key=LEVELS.index)


def unpaced(who: dict, rings=None) -> dict:
    """who ({user: [Push]}) for a doorbell ring (#86): it reaches those in rings (none: everyone in who)
    however busy their groups are, and isn't one of the few alerts those get."""
    return {u: [x._replace(pace="all") for x in g] if rings is None or u in rings else g for u, g in who.items()}


def as_loud(who: dict, rings: dict) -> dict:
    """who, for something seen at a ring (a courier): at least as loud as the ring is for those who get rings."""
    return {u: [x._replace(level=loudest([x.level, *(r.level for r in rings.get(u, ()))])) for x in g] for u, g in who.items()}


def wants_push(prefs: dict, view: dict, kind: str, at=None) -> bool:
    return bool(pushing(prefs, view, kind, at))


class Pace:
    """Each person's bursts, per group: the first few alerts, then quiet while the group stays busy."""

    def __init__(self) -> None:
        self._seen: dict[tuple[str, int], list] = {}  # (user, group): [alerts sent this burst, last detection]

    def heard(self, who: dict, now: float) -> None:
        """A detection these groups push ({user: [Push]}), sent or not: it keeps a burst going."""
        for uid, groups in who.items():
            for i, pace, _ in groups:
                if PACES[pace]:
                    s = self._seen.setdefault((uid, i), [0, now])
                    if now - s[1] >= PACES[pace][1]:
                        s[0] = 0
                    s[1] = now

    def take(self, who: dict) -> dict[str, str]:
        """Who gets this alert, each at the loudest of their groups not yet quiet; it counts against each of those."""
        out: dict[str, str] = {}
        for uid, groups in who.items():
            for i, pace, level in groups:
                if PACES[pace]:
                    s = self._seen.setdefault((uid, i), [0, 0.0])
                    if s[0] >= PACES[pace][0]:
                        continue
                    s[0] += 1
                out[uid] = loudest([level, out.get(uid, level)])
        return out


def card_views(found: list[dict]) -> list[dict]:
    """The views (pushes.views) for the card, in its kinds: each can push what it covers."""
    return [{"key": e["key"], "ch": e["channel"], "name": e["title"], "kinds": [VIEW_KIND[k] for k in e["kinds"]],
             "look": e.get("look", "describe")} | ({"every_motion": True} if e.get("every_motion") else {})
            | ({"box": e["box"]} if "box" in e else {})
            | ({"events": [{k: v[k] for k in ("id", "name", "ask", "emoji", "from", "silence") if k in v} for v in e["events"]]} if "events" in e else {})
            for e in found]


def _store(hass):
    from homeassistant.helpers.storage import Store

    if STORE_KEY not in hass.data:
        hass.data[STORE_KEY] = Store(hass, 1, STORE_KEY)
    return hass.data[STORE_KEY]


async def async_upgrade(store, lock) -> None:
    async with lock:
        users = await store.async_load() or {}
        new = {uid: p | {"groups": [upgrade(g) for g in p.get("groups") or []]} for uid, p in users.items()}
        if new != users:
            await store.async_save(new)


async def async_pushers(hass, view: dict, kind: str, at=None) -> dict[str, list[Push]]:
    """Who pushes this kind from this view at this time (house time; none: any), by user: their groups that do."""
    from homeassistant.util import dt as dt_util

    local = dt_util.as_local(at) if at else None
    users = await _store(hass).async_load() or {}
    return {uid: g for uid, p in users.items() if (g := pushing(p, view, kind, local))}


async def async_event_wants(hass, view: dict, kind: str, at=None) -> tuple[dict, list[dict], dict]:
    """A view's own events from this detection kind (#44): (event id -> who pushes it, those anyone pushes, shows
    or silences, event id -> {user: groups that silence it})."""
    evs = [v for v in view.get("events") or [] if v.get("from") == kind and "box" not in view]
    if not evs:
        return {}, [], {}
    who_by = {v["id"]: await async_pushers(hass, view, v["id"], at) for v in evs}
    shown = await async_shown(hass, view)
    users = await _store(hass).async_load() or {}
    hush = {v["id"]: h for v in evs if v.get("silence")
            and (h := {u: s for u, p in users.items() if (s := silencing(p, view, v["id"]))})}
    return who_by, [v for v in evs if who_by[v["id"]] or v["id"] in shown or v["id"] in hush], hush


async def async_no_false_alarms(hass) -> dict[str, set[int]]:
    users = await _store(hass).async_load() or {}
    return {uid: no_false_alarms(p) for uid, p in users.items()}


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
    return list(phones(hass, await async_pushers(hass, view, kind, at)))


def phones(hass, who: dict) -> dict:
    """notify service (mobile_app_*) of each of these users' phones -> what who has for its owner."""
    from homeassistant.util import slugify

    out = {}
    for entry in hass.config_entries.async_entries("mobile_app"):
        svc = f"mobile_app_{slugify(entry.data.get('device_name', ''))}"
        if (uid := entry.data.get("user_id")) not in who:
            continue
        if hass.services.has_service("notify", svc):
            out[svc] = who[uid]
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
    hass.async_create_task(async_upgrade(store, lock))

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
    import datetime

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

    # Alert schedules (#34): 2026-12-07 is a Monday
    def at(day, hour, minute=0):
        return datetime.datetime(2026, 12, 7 + day, hour, minute)

    def group(name, when, **more):
        return {"name": name, "views": ["yard"], "feed": [], "push": ["person"], "when": when} | more

    h = clean({"groups": [group("Yard", [{"days": WEEK, "hours": [420, 1320]}], pace="fewer"),
                          group("Night", [{"days": ["6", 0, 1, 2, 3, 4, 5], "hours": ["1320", 420]}], pace="all")]})
    assert h["groups"][1]["when"] == [{"days": WEEK, "hours": [1320, 420]}] and "pace" not in h["groups"][1], h
    for bad in ([{"days": []}], [{"days": [7]}], [{}], [{"days": [0]}] * 8,
                [{"days": [0], "hours": [5, 5]}], [{"days": [0], "hours": [0, DAY]}], [{"days": [0], "hours": [1]}]):
        try:
            clean({"groups": [group("a", bad)]})
        except (ValueError, KeyError):
            continue
        raise AssertionError(bad)
    assert pushing(h, yard, "person", at(0, 8)) == [Push(0, "fewer")] and pushing(h, yard, "person", at(0, 23)) == [Push(1)]
    assert pushing(h, yard, "person", at(0, 6, 59)) == [Push(1)] and pushing(h, yard, "person", at(0, 22)) == [Push(1)], "to is not included"
    assert len(pushing(h, yard, "person")) == 2, "no time given: any time"
    weekend = clean({"groups": [group("w", [{"days": [5, 6]}])]})
    assert [wants_push(weekend, yard, "person", at(d, 12)) for d in WEEK] == [False] * 5 + [True] * 2
    fri = [{"days": [4], "hours": [1080, 360]}]
    assert in_when(fri, at(4, 18)) and in_when(fri, at(5, 3)), "Friday night runs into Saturday"
    assert not in_when(fri, at(4, 3)) and not in_when(fri, at(5, 19))
    assert in_when([{"days": [6], "hours": [1080, 360]}], at(0, 3)), "Sunday night runs into Monday"
    mixed = fri + [{"days": [5]}]
    assert in_when(mixed, at(5, 12)) and not in_when(mixed, at(3, 12)), "any line will do"
    old = group("old", None, hours=[420, 1320])
    assert clean({"groups": [old]})["groups"][0]["when"] == [{"days": WEEK, "hours": [420, 1320]}], "COMPAT"
    assert not wants_push({"groups": [old]}, yard, "person", at(0, 23)), "COMPAT"
    pace, who = Pace(), {"me": [Push(0, "fewer")], "you": [Push(0)]}
    sent = []
    for t in range(0, 300, 30):  # yardwork: through the gate every 30s
        pace.heard(who, t)
        sent.append(pace.take(who))
    assert [("me" in s) for s in sent] == [True] * 5 + [False] * 5 and all("you" in s for s in sent), sent
    pace.heard(who, 270 + 599)
    assert "me" not in pace.take(who), "a lull shorter than 10 minutes: still quiet"
    pace.heard(who, 869 + 600)
    assert "me" in pace.take(who), "after 10 quiet minutes: the next one gets through"
    two = {"me": [Push(0, "first", "critical"), Push(1, "all", "quiet")]}
    pace = Pace()
    assert [pace.take(two)["me"] for _ in range(4)] == ["critical"] * 2 + ["quiet"] * 2, \
        "the loudest of my groups that push it; once that one's had its few, the other still does, as quietly as it says"
    ring = unpaced(who | {"them": [Push(0, "fewer")]}, {"me"})
    assert ring == {"me": [Push(0)], "you": [Push(0)], "them": [Push(0, "fewer")]}, ring
    assert unpaced({"me": [Push(0, "first"), Push(2)]}) == {"me": [Push(0), Push(2)]}

    # How hard each alert reaches the phone (#59): normal unless the group says, and a ring has its own say
    loud = clean({"groups": [group("a", None, push=["person", "doorbell"]), group("b", None, push=["person", "doorbell"], level="urgent", ring="quiet"),
                             group("c", None, level="normal", ring="critical")]})
    assert [(g.get("level"), g.get("ring")) for g in loud["groups"]] == [(None, None), ("urgent", "quiet"), (None, None)], loud
    assert [x.level for x in pushing(loud, yard, "person")] == ["normal", "urgent", "normal"]
    assert [x.level for x in pushing(loud, yard, "doorbell")] == ["critical", "quiet"]
    for bad in ({"level": "loud"}, {"ring": "off"}):
        try:
            clean({"groups": [group("a", None, **bad)]})
        except ValueError:
            continue
        raise AssertionError(bad)
    courier = {"me": [Push(0)], "you": [Push(1, "all", "urgent")]}
    assert as_loud(courier, {"me": [Push(0, "all", "critical")]}) == {"me": [Push(0, "all", "critical")], "you": courier["you"]}
    assert as_loud({"me": [Push(1, "all", "urgent")]}, {"me": [Push(0, "all", "quiet")]}) == {"me": [Push(1, "all", "urgent")]}, "never quieter"
    assert card_views([{"key": "doorbell", "channel": 5, "title": "Front door", "kinds": ["visitor", "motion"]}]) == \
        [{"key": "doorbell", "ch": 5, "name": "Front door", "kinds": ["doorbell", "motion"], "look": "describe"}]
    ev = [{"key": "opened", "id": "mail.opened", "name": "Mailbox opened", "ask": "Mail?"}]
    mail = {"key": "mail", "channel": 5, "title": "Mail", "kinds": ["person"], "look": "describe", "box": [0, 0, 0.5, 0.5], "events": ev}
    assert card_views([mail])[0] == {"key": "mail", "ch": 5, "name": "Mail", "kinds": ["person"], "look": "describe",
                                     "box": [0, 0, 0.5, 0.5], "events": [{"id": "mail.opened", "name": "Mailbox opened", "ask": "Mail?"}]}, \
        "the card shows a box and its events (#43, #47)"
    p = clean({"groups": [{"name": "Mail", "views": ["mail"], "feed": ["mail.opened", "person", "nope", "mail.Bad"], "push": ["mail.opened"]}]})
    assert p["groups"][0]["feed"] == ["person", "mail.opened"] and p["groups"][0]["push"] == ["mail.opened"], p
    assert pushing(p, {"key": "mail", "channel": 5}, "mail.opened") == [Push(0)]
    p = clean({"groups": [{"name": "G", "views": ["garage"], "feed": ["animal"], "push": ["animal"], "silence": ["garage.bug", "nope"]},
                          {"name": "H", "views": ["garage"], "feed": [], "push": ["animal"]}]})
    assert p["groups"][0]["silence"] == ["garage.bug"] and "silence" not in p["groups"][1], p
    garage = {"key": "garage", "channel": 0}
    assert silencing(p, garage, "garage.bug") == {0} and silencing(p, yard, "garage.bug") == set()
    assert unsilenced({"me": [Push(0), Push(1)], "you": [Push(0, "fewer")]}, {"me": {0}, "you": {0}}) == {"me": [Push(1)]}, \
        "a group that silences bugs drops out; my other group still pushes the animal"
    p = clean({"groups": [{"name": "Quiet", "views": ["attic"], "feed": [], "push": ["person"], "false_alarms": False},
                          {"name": "All", "views": ["attic"], "feed": [], "push": ["person"], "false_alarms": True}]})
    assert "false_alarms" not in p["groups"][0] and p["groups"][1]["false_alarms"] is True, p
    assert no_false_alarms(p) == {0} and no_false_alarms({"groups": [{"name": "saved before #78"}]}) == {0} and no_false_alarms({}) == set()
    assert set(CARD_KIND.values()) == set(VIEW_KIND.values()) == set(PUSH_KINDS)
    print("ok")
