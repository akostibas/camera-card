"""Each person's own card settings (#24): camera groups and what each group shows in the feed.

Not part of upstream HA: added by camera-card. Kept per Home Assistant user, so they follow a person
between devices; anyone signed in can read and change their own, and only their own.
"""

# HA is imported inside async_setup_prefs so the self-check can run without it.

STORE_KEY = "reolink_prefs"
KINDS = ("person", "vehicle", "animal", "doorbell", "motion", "sched")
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
                     "feed": [k for k in KINDS if k in g["feed"]]})
    return {"groups": out}


def async_setup_prefs(hass) -> None:
    import asyncio

    from aiohttp import web
    from homeassistant.components.http import HomeAssistantView
    from homeassistant.helpers.storage import Store

    store = Store(hass, 1, STORE_KEY)
    lock = asyncio.Lock()

    class PrefsView(HomeAssistantView):
        """GET: the signed-in person's settings, or {} before they save any. POST: replace them."""

        requires_auth = True
        url = "/api/reolink/prefs"
        name = "api:reolink_prefs"

        async def get(self, request: web.Request) -> web.Response:
            users = await store.async_load() or {}
            return self.json(users.get(request["hass_user"].id, {}))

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
    p = clean({"groups": [{"name": " Street ", "cams": [5, "5"], "feed": ["person", "bogus", "doorbell"]},
                          {"name": "", "cams": [5, 1], "feed": KINDS}]})
    assert p == {"groups": [{"name": "Street", "cams": [5], "feed": ["person", "doorbell"]},
                            {"name": "Cameras", "cams": [1], "feed": list(KINDS)}]}, p  # a camera lives in one group
    for bad in ({"groups": []}, {"groups": "x"}, {}, {"groups": [{"name": "a", "cams": ["x"], "feed": []}]}):
        try:
            clean(bad)
        except (ValueError, KeyError, TypeError):
            continue
        raise AssertionError(bad)
    print("ok")
