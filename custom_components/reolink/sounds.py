"""Hear a machine that hums at a steady pitch (a pump, a fan) in the sound of a camera feed already held.

Not part of upstream HA: added by camera-card. Read at startup from `sounds:` in /config/camera_alerts.yaml
(shape in alerts/example.yaml). Each is binary_sensor.<key>, on while it runs, and sensor.<key>_runs, how many
times it has. The first's `maybe` is when something like it was last heard, too muddied to count: an alert about a
silent machine should wait for that to be silent too (#88). No sound is kept. To work out a sound's numbers: .claude/skills/listen-for-a-sound.

  python3 sounds.py SETTINGS.yaml KEY RECORDING...   the runs it hears in recordings (needs av, numpy, pyyaml)
"""
import re
import time
from collections import deque

import numpy as np

# HA is imported inside the functions below so the listener runs without it.

DEFAULTS = {"loudness": -60, "stands_out": 18, "sharp_edges": 10, "at_least": 3}
LIMITS = {"tone": (40, 7000), "loudness": (-100, 0), "stands_out": (6, 60), "sharp_edges": (3, 60), "at_least": (1, 600)}
LOOKS = 8  # a second, each over one second of sound: 1 Hz steps in pitch
NEAR, FAR = 7, 16  # Hz either side of the tone that it has to stand out from
MAYBE = 4  # dB less than stands_out that still may be it, and is if it starts sharply enough
STEADY = 30  # seconds: a hum longer than this is some other machine's, not a muddied run
DEAF = 30  # seconds without sound before the sensor stops claiming to know
SIGNAL = "reolink_sound"


class Listener:
    """Give it sound as it comes; it says when the machine starts, stops, and has done a whole run."""

    def __init__(self, tone: float, loudness: float = -60, stands_out: float = 18, sharp_edges: float = 10, at_least: float = 3):
        self.tone, self.loudness, self.stands_out, self.sharp = tone, loudness, stands_out, sharp_edges
        self.rate = next(r for r in (1000, 2000, 4000, 8000, 16000) if r >= 2.2 * (tone + FAR))
        self.hop = self.rate // LOOKS
        self.k = round(at_least * LOOKS)
        self._window = np.hanning(self.rate) / (self.rate / 4)  # so 0 dB is the loudest tone a microphone can record
        self._x = np.zeros(0, np.float32)
        self._n = 0  # looks taken
        self._looks: deque = deque(maxlen=self.k + 10 * LOOKS)  # (dB over its neighbours, dB, Hz)
        self._on = None  # {start, level, out: how far it stands out} while it runs
        self._ended = None  # a run waiting to hear that it really went quiet
        self._maybe = None  # [start, last look] of what may be it
        self._off = 0  # the look its last run ended at

    def hear(self, x: np.ndarray) -> list[tuple]:
        """x: samples at self.rate. What happened, timed in seconds since the first sample:
        ("on", start), ("off", end), and once the quiet after it is heard ("run", start, seconds, loudness, stands out).
        ("maybe", end) is something like it that came and went, without an "on"."""
        self._x = np.concatenate([self._x, x])
        out = []
        while len(self._x) >= self.rate:
            self._looks.append(self._look(self._x[:self.rate]))
            self._x = self._x[self.hop:]
            self._n += 1
            out += self._judge() + self._like()
        return out

    def _look(self, x: np.ndarray) -> tuple[float, float, float]:
        p = np.abs(np.fft.rfft(x * self._window)) ** 2 + 1e-12
        t = round(self.tone)
        beside = np.median(np.r_[p[t - FAR:t - NEAR + 1], p[t + NEAR:t + FAR + 1]])
        at = t - 2 + int(p[t - 2:t + 3].argmax())
        a, b, c = np.log(p[at - 1:at + 2])
        level = 10 * np.log10(p[t - 1:t + 2].max())
        return level - 10 * np.log10(beside), level, at + 0.5 * (a - c) / (a - 2 * b + c - 1e-12)

    def _at(self, back: int) -> float:
        """When the look `back` looks ago was, by the middle of its second."""
        return (self._n - 1 - back) / LOOKS + 0.5

    def _judge(self) -> list[tuple]:
        s = np.array(self._looks)
        out = []
        if self._ended and self._n >= self._ended["look"] + 3 * LOOKS:  # 1 to 3s after it stopped
            e, self._ended = self._ended, None
            if e["level"] - np.median(s[-2 * LOOKS:, 1]) >= self.sharp:
                out.append(("run", e["start"], e["end"] - e["start"], e["level"], e["out"]))
        if self._on:
            quiet = (s[-6:, 1] < self._on["level"] - 6) | (s[-6:, 0] < 6)
            if quiet.all():
                end = self._at(6)
                self._ended = self._on | {"end": end, "look": self._n - 6}
                self._on, self._off = None, self._n
                out.append(("off", end))
            elif len(s) >= 5 * LOOKS:  # a long run's loudness may drift
                self._on["level"] = float(np.median(s[-5 * LOOKS:-LOOKS, 1])) if self._long() else self._on["level"]
            return out
        if len(s) < self.k + 3 * LOOKS:
            return out
        now = s[-self.k:]
        level = float(np.median(now[:, 1]))
        back = self.k - 1
        while s[-back - 1, 1] <= level - 6:  # 6 dB down is where half a look's second has the hum: its edge
            back -= 1
        while back + 1 < len(s) and s[-back - 2, 1] > level - 6:
            back += 1
        edge = len(s) - back - 1
        if back < self.k - 1 or edge < 2 * LOOKS:
            return out
        # Judged at its edge, however long ago that was: noise as it starts would otherwise hide the whole run (#88).
        before = np.median(s[max(0, edge - 3 * LOOKS):edge - LOOKS, 1])
        rise = min(level, np.median(s[edge + 4:edge + 4 + LOOKS, 1])) - before
        off = abs(np.median(now[:, 2]) - self.tone)
        slid = abs(np.median(now[:self.k // 2, 2]) - np.median(now[self.k // 2:, 2]))  # an engine changing speed
        faint = MAYBE if off <= 0.35 and rise >= 2 * self.sharp else 0  # noise all through a run hides its hum, not its sharp start
        if (level >= self.loudness and np.median(now[:, 0]) >= self.stands_out - faint and rise >= self.sharp and slid <= 1 and (now[:, 1] > level - 6).mean() >= 0.8
                # a motor's own turning can sit within 1 Hz of its hum and pull the pitch: then only very sharp edges do
                and (off <= 0.35 or (off <= 1.5 and rise >= 2 * self.sharp))):
            start = self._at(back)
            if self._ended and start < self._ended["end"]:  # it hadn't stopped, only dipped after a loud start
                start, self._ended = self._ended["start"], None
            self._on = {"start": start, "level": level, "out": float(np.median(now[:, 0]))}
            out.append(("on", start))
        return out

    def _like(self) -> list[tuple]:
        if self._on or self._n < self._off + self.k or len(self._looks) < self.k:
            self._maybe = None
            return []
        now = np.array(self._looks)[-self.k:]
        out, level, hz = np.median(now, axis=0)
        slid = abs(np.median(now[:self.k // 2, 2]) - np.median(now[self.k // 2:, 2]))
        if level >= self.loudness and out >= self.stands_out - MAYBE and abs(hz - self.tone) <= 0.35 and slid <= 1:
            self._maybe = [self._maybe[0] if self._maybe else self._at(self.k - 1), self._n]
        elif self._maybe and self._n >= self._maybe[1] + LOOKS:
            (start, last), self._maybe = self._maybe, None
            end = self._at(self._n - last)
            if end - start < STEADY:
                return [("maybe", end)]
        return []

    def _long(self) -> bool:
        return self._at(0) - self._on["start"] > 10


class Ear:
    """A Listener on a camera feed. The feed calls it with each piece of sound, or None when it reconnects."""

    def __init__(self, cfg: dict, tell):
        self._cfg, self._tell = {k: cfg.get(k, DEFAULTS.get(k)) for k in ("tone", *DEFAULTS)}, tell
        self.heard = 0.0  # when sound last came; a camera with its microphone off sends pure silence
        self._fresh()

    def _fresh(self) -> None:
        import av

        self._ear, self._got = Listener(**self._cfg), 0
        self._resample = av.AudioResampler(format="flt", layout="mono", rate=self._ear.rate)

    def __call__(self, now: float, frame) -> None:
        if frame is None:
            self._fresh()
            self._tell("off", now)
            return
        for f in self._resample.resample(frame):
            x = f.to_ndarray().ravel()
            self._got += len(x)
            if np.any(x):
                self.heard = time.time()
            for what, at, *more in self._ear.hear(x):
                self._tell(what, now - self._got / self._ear.rate + at, *more)


def errors(settings: dict, names: dict | None = None) -> list[str]:
    """What's wrong with `sounds:`, in words for the admin. names: lower-cased camera name -> channel."""
    sounds = (settings or {}).get("sounds")
    if sounds is None:
        return []
    if not isinstance(sounds, dict):
        return ["sounds: a list of names, each with a camera and a tone"]
    out = []
    for key, cfg in sounds.items():
        if not re.fullmatch(r"[a-z0-9]+(_[a-z0-9]+)*", str(key)):
            out.append(f"sounds: {key}: lower-case letters, numbers and single underscores only")
        if not isinstance(cfg, dict):
            out.append(f"sounds: {key}: needs a camera and a tone")
            continue
        if extra := [k for k in cfg if k not in {"name", "camera", *LIMITS}]:
            out.append(f"sounds: {key}: {', '.join(map(str, extra))} isn't a setting here (typo?)")
        if "camera" not in cfg or (names is not None and str(cfg["camera"]).strip().lower() not in names):
            out.append(f"sounds: {key}: no camera called {cfg.get('camera')}" + (f" (the NVR has {', '.join(sorted(names))})" if names else ""))
        for k, (lo, hi) in LIMITS.items():
            v = cfg.get(k, DEFAULTS.get(k))
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not lo <= v <= hi:
                out.append(f"sounds: {key}: {k} is a number from {lo} to {hi}")
    return out


def _title(key: str, cfg: dict) -> str:
    return cfg.get("name") or key.replace("_", " ").capitalize()


async def _settings(hass, config_entry) -> tuple[dict, dict, list[str]]:
    """({key: its settings}, camera names, what's wrong). One mistake leaves them all off, as a save would refuse it."""
    import yaml

    from .pushes import camera_names
    from .tuning import SETTINGS_FILE

    def _read() -> dict:
        try:
            with open(hass.config.path(SETTINGS_FILE)) as f:
                return yaml.safe_load(f) or {}
        except FileNotFoundError:
            return {}

    settings = await hass.async_add_executor_job(_read)
    names = camera_names(config_entry.runtime_data.host.api)
    wrong = errors(settings, names)
    return {} if wrong else settings.get("sounds") or {}, names, wrong


def async_setup_sounds(hass, config_entry) -> None:
    import logging
    from datetime import timedelta

    from homeassistant.core import callback
    from homeassistant.helpers.dispatcher import async_dispatcher_send
    from homeassistant.helpers.event import async_track_time_interval

    from .rolling import EARS

    log = logging.getLogger(__name__)

    async def _start() -> None:
        sounds, names, wrong = await _settings(hass, config_entry)
        for err in wrong:
            log.error("%s", err)
        ears = {}
        for key, cfg in sounds.items():
            def _tell(what, at, *run, key=key) -> None:  # from the feed's thread
                hass.loop.call_soon_threadsafe(async_dispatcher_send, hass, f"{SIGNAL}_{key}", what, at, *run)

            ears[key], ch = Ear(cfg, _tell), names[str(cfg["camera"]).strip().lower()]
            EARS.setdefault(ch, []).append(ears[key])
            config_entry.async_on_unload(lambda ch=ch, ear=ears[key]: ear in EARS[ch] and EARS[ch].remove(ear))

        @callback
        def _check(_now) -> None:
            for key, ear in ears.items():
                async_dispatcher_send(hass, f"{SIGNAL}_{key}", "hearing" if time.time() - ear.heard < DEAF else "deaf", 0)

        if ears:
            config_entry.async_on_unload(async_track_time_interval(hass, _check, timedelta(seconds=10)))
            log.info("Listening for: %s", ", ".join(ears))

    config_entry.async_create_background_task(hass, _start(), "reolink sounds setup")


async def async_running_sensors(hass, config_entry) -> list:
    """binary_sensor.<key>: on while the machine runs, unavailable while its camera sends no sound."""
    from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
    from homeassistant.core import callback
    from homeassistant.helpers.dispatcher import async_dispatcher_connect
    from homeassistant.helpers.event import async_call_later
    from homeassistant.util import dt as dt_util

    host_id = config_entry.runtime_data.host.unique_id

    class Running(BinarySensorEntity):
        _attr_should_poll = False
        _attr_device_class = BinarySensorDeviceClass.RUNNING
        _attr_available = False

        def __init__(self, key: str, cfg: dict) -> None:
            self._key, self._late, self._ending, self._from = key, 0.0, None, 0.0
            self._attr_unique_id = f"{host_id}_sound_{key}"
            self._attr_name = _title(key, cfg)
            self.entity_id = f"binary_sensor.{key}"
            self._attr_extra_state_attributes = {"camera": cfg["camera"]}

        async def async_added_to_hass(self) -> None:
            self.async_on_remove(async_dispatcher_connect(self.hass, f"{SIGNAL}_{self._key}", self._got))
            self.async_on_remove(lambda: self._ending and self._ending())

        @callback
        def _over(self, _now=None) -> None:
            self._ending = None
            self._attr_is_on = False
            self.async_write_ha_state()

        @callback
        def _got(self, what: str, at: float, *run: float) -> None:
            if what == "maybe":
                self._attr_extra_state_attributes = self._attr_extra_state_attributes | {"maybe": dt_util.utc_from_timestamp(at).isoformat(timespec="seconds")}
                self.async_write_ha_state()
                return
            if what == "off" and self._attr_is_on:
                # "on" comes at_least seconds late, "off" under one: evened out, the history shows a run's true length
                if not self._ending:
                    self._ending = async_call_later(self.hass, max(0, at + self._late - time.time()), self._over)
                return
            if what == "on" and self._ending:
                self._ending()
                self._ending = None
                if abs(at - self._from) < 0.5:  # the same run after all
                    return
                self._over()
            was = (self._attr_available, self._attr_is_on)
            if what in ("on", "off"):
                self._attr_is_on = what == "on"
                self._late = time.time() - at
                self._from = at if what == "on" else self._from
            elif what in ("hearing", "deaf"):
                self._attr_available = what == "hearing"
                self._attr_is_on = bool(self._attr_is_on) and self._attr_available
            if (self._attr_available, self._attr_is_on) != was:
                self.async_write_ha_state()

    sounds, _, _ = await _settings(hass, config_entry)
    return [Running(key, cfg) for key, cfg in sounds.items()]


async def async_run_sensors(hass, config_entry) -> list:
    """sensor.<key>_runs: whole runs heard so far, for Home Assistant's hourly statistics; the last one's details."""
    from homeassistant.components.sensor import RestoreSensor, SensorStateClass
    from homeassistant.core import callback
    from homeassistant.helpers.dispatcher import async_dispatcher_connect
    from homeassistant.util import dt as dt_util

    host_id = config_entry.runtime_data.host.unique_id

    class Runs(RestoreSensor):
        _attr_should_poll = False
        _attr_state_class = SensorStateClass.TOTAL_INCREASING
        _attr_native_unit_of_measurement = "runs"
        _attr_icon = "mdi:counter"

        def __init__(self, key: str, cfg: dict) -> None:
            self._key, self._last = key, None
            self._attr_unique_id = f"{host_id}_sound_{key}_runs"
            self._attr_name = f"{_title(key, cfg)} runs"
            self.entity_id = f"sensor.{key}_runs"
            self._attr_native_value = 0
            self._attr_extra_state_attributes = {}

        async def async_added_to_hass(self) -> None:
            if (old := await self.async_get_last_sensor_data()) and old.native_value is not None:
                self._attr_native_value = int(old.native_value)
            if state := await self.async_get_last_state():
                self._attr_extra_state_attributes = {k: state.attributes[k] for k in ("last_run", "seconds", "loudness", "gap") if k in state.attributes}
            self.async_on_remove(async_dispatcher_connect(self.hass, f"{SIGNAL}_{self._key}", self._got))

        @callback
        def _got(self, what: str, at: float, *run: float) -> None:
            if what == "deaf":
                self._last = None
            if what != "run":
                return
            seconds, loudness, _ = run
            self._attr_native_value += 1
            # no gap over a restart or a spell without sound: a run missed meanwhile would double it
            self._attr_extra_state_attributes = {"last_run": dt_util.utc_from_timestamp(at).isoformat(timespec="seconds"),
                                                 "seconds": round(seconds, 1), "loudness": round(loudness),
                                                 "gap": round(at - self._last) if self._last else None}
            self._last = at
            self.async_write_ha_state()

    sounds, _, _ = await _settings(hass, config_entry)
    return [Runs(key, cfg) for key, cfg in sounds.items()]


def runs(cfg: dict, path: str) -> list[tuple[float, float, float, float]]:
    """(seconds in, seconds long, loudness, stands out) of each whole run in a recording. One within 6s of either end isn't counted."""
    import av

    found = []
    ear = Ear(cfg, lambda what, at, *more: what == "run" and found.append((at, *more)))
    with av.open(path) as c:
        for f in c.decode(c.streams.audio[0]):
            ear(ear._got / ear._ear.rate + f.samples / f.sample_rate, f)
    return found


if __name__ == "__main__":
    import sys

    import yaml

    if len(sys.argv) < 4:
        sys.exit(__doc__)
    with open(sys.argv[1]) as fh:
        listed = yaml.safe_load(fh)
    if problems := errors(listed):
        sys.exit("\n".join(problems))
    for recording in sys.argv[3:]:
        for start, length, loud, beside in runs(listed["sounds"][sys.argv[2]], recording):
            print(f"{recording}  {int(start // 60)}:{start % 60:04.1f}  {length:.1f}s  loudness {loud:.0f}  stands out {beside:.0f}")
