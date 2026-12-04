"""Each person's own card settings (#24): groups of views (#35), what each group shows in the feed and what it pushes.

Not part of upstream HA: added by camera-card. Kept per Home Assistant user, so they follow a person
between devices; anyone signed in can read and change their own, and only their own. Pushes go to the
Home Assistant app on each of that person's phones (#33).
"""

# HA is imported inside the async functions so the self-check can run without it.
import logging

STORE_KEY = "reolink_prefs"
KINDS = ("person", "vehicle", "animal", "doorbell", "motion", "sched")
PUSH_KINDS = KINDS[:-1]  # a scheduled recording isn't an event: nothing to push
# The kind each detection is, by the trigger name pushes.py and unpushed.py use
CARD_KIND = {"Person": "person", "Vehicle": "vehicle", "Animal": "animal", "Visitor": "doorbell", "Motion": "motion"}
# ... and by the kind a view lists (pushes.KINDS)
VIEW_KIND = {"person": "person", "vehicle": "vehicle", "animal": "animal", "visitor": "doorbell", "motion": "motion"}
MAX_GROUPS = 12
NAME_MAX = 40
KEY_MAX = 80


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
        out.append({"name": str(g["name"]).strip()[:NAME_MAX] or "Cameras", "views": views,
                    "feed": [k for k in KINDS if k in g["feed"]],
                    "push": [k for k in PUSH_KINDS if k in (g.get("push") or [])]} | ({"cams": cams} if cams else {}))
    return {"groups": out}


def wants_push(prefs: dict, view: dict, kind: str) -> bool:
    """Whether any of these groups pushes this kind from this view ({key, channel})."""
    return any(kind in g.get("push", []) and (view["key"] in g.get("views", []) or view["channel"] in g.get("cams", []))
               for g in (prefs or {}).get("groups") or [])  # COMPAT: cams, as clean's


def card_views(found: list[dict]) -> list[dict]:
    """The views (pushes.views) for the card, in its kinds: each can push what it covers."""
    return [{"key": e["key"], "ch": e["channel"], "name": e["title"], "kinds": [VIEW_KIND[k] for k in e["kinds"]],
             "look": e.get("look", "describe")} | ({"box": e["box"], "ask": e["ask"]} if "box" in e else {}) for e in found]


def _store(hass):
    from homeassistant.helpers.storage import Store

    if STORE_KEY not in hass.data:
        hass.data[STORE_KEY] = Store(hass, 1, STORE_KEY)
    return hass.data[STORE_KEY]


async def async_push_targets(hass, view: dict, kind: str) -> list[str]:
    """notify services (mobile_app_*) of every phone whose owner pushes this kind from this view."""
    from homeassistant.util import slugify

    users = await _store(hass).async_load() or {}
    who = {uid for uid, p in users.items() if wants_push(p, view, kind)}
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
    assert card_views([{"key": "doorbell", "channel": 5, "title": "Front door", "kinds": ["visitor", "motion"]}]) == \
        [{"key": "doorbell", "ch": 5, "name": "Front door", "kinds": ["doorbell", "motion"], "look": "describe"}]
    mail = {"key": "mail", "channel": 5, "title": "Mail", "kinds": ["person"], "look": "describe", "box": [0, 0, 0.5, 0.5], "ask": "Mail?"}
    assert card_views([mail])[0] == {"key": "mail", "ch": 5, "name": "Mail", "kinds": ["person"], "look": "describe",
                                          "box": [0, 0, 0.5, 0.5], "ask": "Mail?"}, "the card shows a box and its question (#43)"
    assert set(CARD_KIND.values()) == set(VIEW_KIND.values()) == set(PUSH_KINDS)
    print("ok")
