"""reolink.keep_description: what an alert said about a moment on a camera, so the card says it too.

Not part of upstream HA: added by camera-card. One JSON line
per description in /config/reolink_descriptions.jsonl; card_api attaches them to recordings. A box's event
(#47), like "mail.opened", is kept the same way, with or without words, and so is why (#24): for a detection,
who it alerted or why nobody, and whether it was described or why not.
"""
import bisect
import json
import threading
from pathlib import Path

# HA is imported inside async_setup_descriptions so the self-check at the bottom runs without it.

FILE = "reolink_descriptions.jsonl"
LEAD = 5  # seconds a description may precede its recording: NVR and HA clocks differ slightly

_lock = threading.Lock()
_by_ch: dict[int, list[tuple[float, str, str, str]]] | None = None  # per channel, by time: (t, text, event, why as JSON)


def _load(path: Path) -> dict[int, list[tuple[float, str, str, str]]]:
    """Caller holds _lock."""
    global _by_ch
    if _by_ch is None:
        _by_ch = {}
        for line in path.read_text().splitlines() if path.exists() else []:
            try:
                d = json.loads(line)
                why = json.dumps(d["why"], sort_keys=True) if d.get("why") else ""
                bisect.insort(_by_ch.setdefault(int(d["ch"]), []), (float(d["t"]), str(d["text"]), str(d.get("event") or ""), why))
            except (ValueError, KeyError, TypeError):
                continue  # a torn last line after a crash
    return _by_ch


def keep(path: Path, ch: int, t: float, text: str, event: str = "", why: dict | None = None) -> None:
    # ponytail: the file only grows (~50 KB a day at 500 descriptions); prune by oldest recording if it ever matters
    with _lock:
        by_ch = _load(path)
        with path.open("a") as f:
            f.write(json.dumps({"ch": ch, "t": t, "text": text} | ({"event": event} if event else {}) | ({"why": why} if why else {})) + "\n")
        bisect.insort(by_ch.setdefault(ch, []), (t, text, event, json.dumps(why, sort_keys=True) if why else ""))


def _during(path: Path, ch: int, start: float, end: float) -> list[tuple[float, str, str, str]]:
    with _lock:
        rows = _load(path).get(ch, [])
        i = bisect.bisect_left(rows, (start - LEAD,))
        j = bisect.bisect_left(rows, (end,))
        return rows[i:j]


def notes(path: Path, ch: int, start: float, end: float) -> list[dict]:
    """What was said, and box events (#47), on channel ch between start and end (epoch seconds), oldest first."""
    return [{"t": t} | ({"text": text} if text else {}) | ({"event": ev} if ev else {}) | ({"why": json.loads(why)} if why else {})
            for t, text, ev, why in _during(path, ch, start, end)]


def async_setup_descriptions(hass) -> None:
    import probatio

    from homeassistant.helpers import config_validation as cv
    from homeassistant.util import dt as dt_util

    from .const import DOMAIN

    async def _async_keep(call) -> None:
        t = dt_util.as_utc(call.data["time"]).timestamp()
        await hass.async_add_executor_job(keep, Path(hass.config.path(FILE)), call.data["channel"], t, call.data["text"],
                                          call.data.get("event", ""), call.data.get("why"))

    hass.services.async_register(
        DOMAIN,
        "keep_description",
        _async_keep,
        schema=probatio.Schema({
            probatio.Required("channel"): cv.positive_int,
            probatio.Required("time"): cv.datetime,
            probatio.Required("text"): probatio.Any(cv.string, ""),
            probatio.Optional("event"): cv.string,
            probatio.Optional("why"): dict,
        }),
    )


if __name__ == "__main__":  # python3 descriptions.py
    import tempfile

    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / FILE
        keep(p, 3, 1000.0, "A man is leaving through the gate.")
        keep(p, 3, 1300.0, "Someone was spotted.")
        keep(p, 0, 1000.0, "The Leaf is pulling into the garage.")
        with p.open("a") as f:
            f.write('{"ch": 3, "t"')  # torn line
        _by_ch = None  # as after a restart
        gate = {"t": 1000.0, "text": "A man is leaving through the gate."}
        assert notes(p, 3, 990.0, 1290.0) == [gate]
        assert notes(p, 3, 1004.0, 1290.0) == [gate], "within LEAD of the start"
        assert notes(p, 3, 1006.0, 1300.0) == [], "end is exclusive: the next recording owns it"
        assert notes(p, 3, 900.0, 2000.0) == [gate, {"t": 1300.0, "text": "Someone was spotted."}]
        assert notes(p, 5, 0.0, 9e9) == []
        e = Path(d) / "events.jsonl"
        keep(e, 5, 2000.0, "", "mail.opened")
        keep(e, 5, 2001.0, "", "mail.near")
        box = [{"t": 2000.0, "event": "mail.opened"}, {"t": 2001.0, "event": "mail.near"}]
        assert notes(e, 5, 1990.0, 2100.0) == box
        _by_ch = None
        assert notes(e, 5, 1990.0, 2100.0) == box, "after a restart too"
        why = {"view": "mail", "kind": "person", "alert": "hours", "look": "none"}
        keep(e, 5, 2000.0, "", why=why)
        _by_ch = None
        assert notes(e, 5, 1999.0, 2001.0)[0] == {"t": 2000.0, "why": why}, "a why sorts beside the rest, and survives a restart"
    print("ok")
