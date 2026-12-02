"""Each person's own card settings (#24): camera groups, what each group shows in the feed and what it pushes.

Not part of upstream HA: added by camera-card. Kept per Home Assistant user, so they follow a person
between devices; anyone signed in can read and change their own, and only their own. Pushes go to the
Home Assistant app on each of that person's phones (#33).
"""

# HA is imported inside the async functions so the self-check can run without it.
import logging

STORE_KEY = "reolink_prefs"
KINDS = ("person", "vehicle", "animal", "doorbell", "motion", "sched")
PUSH_KINDS = KINDS[:-1]  # a scheduled recording isn't an event: nothing to push
MAX_GROUPS = 12
NAME_MAX = 40


def clean(body) -> dict:
    """The settings as stored, from what the card sent; ValueError when it isn't settings at all."""
    groups = body["groups"]
    if not isinstance(groups, list) or not 1 <= len(groups) <= MAX_GROUPS:
        raise ValueError(f"need 1 to {MAX_GROUPS} groups")
    out, seen = [], set()
    for g in groups:
        cams = []
        for c in map(int, g["cams"]):
            if c not in seen:
                seen.add(c)
                cams.append(c)
        out.append({"name": str(g["name"]).strip()[:NAME_MAX] or "Cameras", "cams": cams,
                    "feed": [k for k in KINDS if k in g["feed"]],
                    "push": [k for k in PUSH_KINDS if k in (g.get("push") or [])]})
    return {"groups": out}


def wants_push(prefs: dict, ch: int, kind: str) -> bool:
    """Whether these settings push this kind from this camera. A camera no group names is in the first, as on the card."""
    groups = (prefs or {}).get("groups") or []
    if not groups:
        return False
    g = next((g for g in groups if ch in g["cams"]), groups[0])
    return kind in g.get("push", [])


def pushable(entries: list[dict]) -> dict[int, list[str]]:
    """What each channel alerts on today (pushes.entries), in the card's words: only these can be pushed."""
    out: dict[int, list[str]] = {}
    for e in entries:
        have = out.setdefault(e["channel"], [])
        have += [k for k in ("doorbell" if k == "visitor" else k for k in e["kinds"]) if k not in have]
    return out


def _store(hass):
    from homeassistant.helpers.storage import Store

    if STORE_KEY not in hass.data:
        hass.data[STORE_KEY] = Store(hass, 1, STORE_KEY)
    return hass.data[STORE_KEY]


async def async_push_targets(hass, ch: int, kind: str) -> list[str]:
    """notify services (mobile_app_*) of every phone whose owner pushes this kind from this camera."""
    from homeassistant.util import slugify

    users = await _store(hass).async_load() or {}
    who = {uid for uid, p in users.items() if wants_push(p, ch, kind)}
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

    from .pushes import entries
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
        """GET: the signed-in person's settings ({} before they save any) and what can be pushed. POST: replace them."""

        requires_auth = True
        url = "/api/reolink/prefs"
        name = "api:reolink_prefs"

        async def get(self, request: web.Request) -> web.Response:
            users = await store.async_load() or {}
            found, _ = entries(await hass.async_add_executor_job(_alerts))
            return self.json(users.get(request["hass_user"].id, {}) | {"pushable": pushable(found)})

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
    p = clean({"groups": [{"name": " Street ", "cams": [5, "5"], "feed": ["person", "bogus", "doorbell"], "push": ["doorbell", "sched"]},
                          {"name": "", "cams": [5, 1], "feed": KINDS}]})
    assert p == {"groups": [{"name": "Street", "cams": [5], "feed": ["person", "doorbell"], "push": ["doorbell"]},
                            {"name": "Cameras", "cams": [1], "feed": list(KINDS), "push": []}]}, p  # a camera lives in one group
    for bad in ({"groups": []}, {"groups": "x"}, {}, {"groups": [{"name": "a", "cams": ["x"], "feed": []}]}):
        try:
            clean(bad)
        except (ValueError, KeyError, TypeError):
            continue
        raise AssertionError(bad)
    assert wants_push(p, 5, "doorbell") and not wants_push(p, 5, "person")
    assert not wants_push(p, 1, "person")
    p["groups"][1]["push"] = ["person"]
    assert wants_push(p, 1, "person")
    assert wants_push(p, 7, "doorbell") and not wants_push(p, 7, "person")  # unnamed camera: the first group's choices
    assert not wants_push({}, 5, "person") and not wants_push({"groups": []}, 5, "person")
    assert pushable([{"channel": 5, "kinds": ["visitor"]}, {"channel": 0, "kinds": ["person", "vehicle"]},
                     {"channel": 5, "kinds": ["person", "visitor"]}]) == {5: ["doorbell", "person"], 0: ["person", "vehicle"]}
    print("ok")
