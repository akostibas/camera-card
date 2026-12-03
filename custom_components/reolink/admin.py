"""The card's Admin tab: Home Assistant admins read and replace /config/camera_alerts.yaml (camera-card#42).

Not part of upstream HA. The live file is the only copy that counts: a save is checked first, the old
one kept beside it, and the integration reloaded so alerts use the new settings within seconds.
"""
# HA is imported inside async_setup_admin so the self-check at the bottom runs without it.

KNOWN = {"views", "thresholds", "daily_limit", "tuning", "dashboard", "state_checks", "describer", "notify",
         "cameras"}  # COMPAT: remove "cameras" after 2027-01-03, with pushes.section
MAX_BYTES = 256_000


def check(text: str, names: dict | None = None, able: dict | None = None) -> list[str]:
    """What's wrong with these settings, in words for the admin; [] when they can be saved."""
    import yaml

    try:
        from .pushes import views
    except ImportError:  # run as a script, for the self-check
        from pushes import views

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
    try:
        errors += views(settings, names, able)[1]
    except (AttributeError, TypeError, ValueError) as err:
        errors.append(f"views: {err}")
    return errors


def async_setup_admin(hass) -> None:
    import asyncio
    import os
    import shutil
    import tempfile
    from pathlib import Path

    from aiohttp import web
    from homeassistant.components.http import HomeAssistantView

    from .const import DOMAIN
    from .pushes import camera_names, detects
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
            loaded = hass.config_entries.async_loaded_entries(DOMAIN)
            api = get_host(hass, loaded[0].entry_id).api if loaded else None  # one NVR, as card_api
            errors = check(text, camera_names(api) if api else None, detects(api) if api else None)
            if errors:
                return self.json({"errors": errors}, status_code=400)
            async with lock:
                await hass.async_add_executor_job(_write, text)
            for entry in loaded:  # alerts and state checks read the settings when they start
                hass.config_entries.async_schedule_reload(entry.entry_id)
            return self.json({"saved": True})

    hass.http.register_view(AdminView())


if __name__ == "__main__":  # python3 admin.py
    from pathlib import Path

    example = (Path(__file__).parents[2] / "alerts/example.yaml").read_text()
    names = {"doorbell": 5, "garage": 0, "side yard": 3, "crawl space": 2}
    assert check(example, names) == [], check(example, names)
    assert check("views: [", names)[0].startswith("line 1: not valid YAML"), check("views: [", names)
    assert check("- a\n- b") == ["the settings are a list of sections, like views: and thresholds:"]
    errs = check(example.replace("views:", "veiws:", 1), names)
    assert "veiws: not a section these settings have (typo?)" in errs and "views: needed, or no camera alerts anyone" in errs, errs
    errs = check(example + "\n  porch: {camera: Garage, watch: [visitor]}\n", names, {0: {"person", "motion"}, 5: {"visitor"}})
    assert any("porch: its camera can't detect visitor" in e for e in errs), errs
    assert check("x" * (MAX_BYTES + 1))[0].startswith("too long")
    print("ok")
