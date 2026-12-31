"""A machine is heard through a camera feed, and what only sounds a bit like it isn't. All sound here is made up.

uv run --no-project --python 3.14 --with homeassistant==2026.12.2 --with reolink-aio==0.23.3 --with numpy \
    --with av --with PyTurboJPEG --with ha-ffmpeg python custom_components/test_sounds.py   (needs ffmpeg)
"""
import asyncio
import subprocess
import sys
import tempfile
import time
import wave
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parent.parent))
from custom_components.reolink import rolling, sounds  # noqa: E402

CFG = {"tone": 120, "loudness": -44, "stands_out": 18, "sharp_edges": 10, "at_least": 3}
rng = np.random.default_rng(1)


def hum(secs: float, on: list, rate: int = 1000, tone: float = 120, db: float = -33, noise: float = -60) -> np.ndarray:
    """Noise with a tone at db during each (from, to)."""
    t = np.arange(int(secs * rate)) / rate
    gate = sum(((t >= a) & (t < b)).astype(float) for a, b in on) if on else 0
    return (rng.normal(0, 10 ** (noise / 20), len(t)) + gate * 10 ** (db / 20) * np.sin(2 * np.pi * tone * t)).astype(np.float32)


def heard(x: np.ndarray, piece: int = 64, **cfg) -> list:
    lis = sounds.Listener(**CFG | cfg)
    return [e for i in range(0, len(x), piece) for e in lis.hear(x[i:i + piece])]


def runs(x, **cfg):
    return [(round(e[1], 1), round(e[2], 1)) for e in heard(x, **cfg) if e[0] == "run"]


got = runs(hum(90, [(20, 24.5), (57, 61.5)]))
assert len(got) == 2 and all(abs(s - a) < 0.3 and abs(d - 4.5) < 0.4 for (s, d), a in zip(got, (20, 57))), got
assert runs(hum(40, [(20, 22)])) == [], "shorter than at_least"
assert runs(hum(40, [(20, 24.5)], db=-50)) == [], "too quiet: another machine at the same pitch"
assert runs(hum(40, [(20, 24.5)], tone=123)) == [], "another pitch"
assert len(runs(hum(40, [(20, 24.5)], rate=4000, tone=1000), tone=1000)) == 1, "a higher machine, at a higher sampling rate"
assert len(runs(hum(120, [], db=0) + hum(120, [(30, 120)], db=-55, noise=-90) + hum(120, [(70, 74.5)], noise=-90))) == 1, "over another machine's hum"
t = np.arange(60_000) / 1000
swell = hum(60, []) + (10 ** (-33 / 20) * np.exp(-((t - 30) / 9) ** 2) * np.sin(2 * np.pi * 120 * t)).astype(np.float32)
assert runs(swell) == [], "fades in and out: something passing by"
sweep = hum(60, []) + (10 ** (-33 / 20) * np.sin(2 * np.pi * np.cumsum(90 + t) / 1000)).astype(np.float32)
assert runs(sweep) == [], "an engine sliding through the pitch"

noisy = hum(60, [(30, 38)], db=-37)
noisy[30_200:34_000] += rng.normal(0, 10 ** (-18 / 20), 3800).astype(np.float32)
assert any(e[0] == "on" and 29 < e[1] < 36 for e in heard(noisy, at_least=2.5)), "noise as it starts doesn't hide the rest of its run"
assert not any(e[0] == "on" for e in heard(noisy - hum(60, [(30, 38)], db=-37, noise=-90), at_least=2.5)), "nor is the noise taken for it"
surge = hum(60, [(30, 38)], db=-39) + hum(60, [(30, 32.8)], db=-25, noise=-90)
assert len(got := runs(surge, at_least=2.5)) == 1 and abs(got[0][0] - 30) < 0.4 and abs(got[0][1] - 8) < 0.6, ("one run, though it starts louder than it goes on", got)


def muffled(before: float) -> np.ndarray:
    """Five runs with noise all through each, so the hum stands out some 16 dB, and a quieter hum of the same pitch between them."""
    on = [(a, a + 5) for a in range(30, 180, 30)]
    x = hum(200, on, db=-37, noise=-62) + hum(200, [(a - 25, a) for a, _ in on], db=before, noise=-90)
    for a, b in on:
        x[a * 1000:b * 1000] += rng.normal(0, 10 ** (-29 / 20), 5000).astype(np.float32)
    return x


assert len(got := runs(muffled(-90), at_least=2.5)) == 5, ("noise all through a run doesn't hide one that starts sharply", got)
assert len(got := runs(muffled(-50), at_least=2.5)) <= 1, ("but a fainter hum needs that sharp start", got)


def maybes(x, **cfg):
    return [round(e[1]) for e in heard(x, at_least=2.5, **cfg) if e[0] == "maybe"]


muddied = hum(60, [(30, 36)], db=-37)
muddied[27_000:29_000] += rng.normal(0, 10 ** (-12 / 20), 2000).astype(np.float32)  # a rumble just before it: no jump to hear
assert not any(e[0] == "on" for e in heard(muddied, at_least=2.5)) and [abs(t - 36) < 2 for t in maybes(muddied)] == [True], ("may have run", heard(muddied, at_least=2.5))
assert maybes(hum(90, [(20, 24.5), (57, 61.5)])) == [], "runs heard clearly aren't also maybes"
assert maybes(hum(90, [])) == [] and maybes(hum(60, [(20, 26)], db=-50)) == [] and maybes(hum(60, [(20, 26)], tone=123)) == [], "silence, and other machines"
drone = hum(200, [(0, 200)], db=-37)
drone[60_000:61_000] = 0
assert maybes(drone) == [], "a hum that goes on and on isn't a run"

stuck = heard(hum(300, [(20, 290)]))
assert [e[0] for e in stuck] == ["on", "off", "run"] and 269 < stuck[2][2] < 271, ("on the whole time it runs", stuck)
live = sounds.Listener(**CFG)
assert [e[0] for e in live.hear(hum(24, [(20, 30)]))] == ["on"], "on while it's still running, 4s in"

def rush(x: np.ndarray, at: float, db: float = -20, secs: float = 1.0, fall: float = 20, rate: int = 16000) -> np.ndarray:
    """x with noise that starts at once, and is `fall` dB down after secs."""
    a, n = int(at * rate), int(secs * rate)
    x = x.copy()
    x[a:a + n] += (rng.normal(0, 1, n) * 10 ** ((db - fall * np.arange(n) / n) / 20)).astype(np.float32)
    return x


def rushes(x: np.ndarray, loudness: float = -40, piece: int = 1024) -> list:
    r = sounds.Rush(loudness)
    return [e for i in range(0, len(x), piece) for e in r.hear(x[i:i + piece])]


quiet = hum(20, [], rate=16000, noise=-70)
assert len(got := rushes(rush(quiet, 10))) == 1 and abs(got[0][0] - 10) < 0.2, ("a rush, by when it starts", got)
assert rushes(quiet) == [] and rushes(rush(quiet, 10, db=-45)) == [], "silence, and one too faint"
assert rushes(rush(quiet, 10, secs=0.15, fall=0)) == [], "a bang"
assert rushes(rush(quiet, 5, secs=8, fall=0)) == [], "a hose, or a vacuum"
grows = rush(quiet, 10)
grows[160_000:176_000] = grows[160_000:176_000][::-1]
assert rushes(grows) == [], "a rush that grows is a car, or a door"
whistle = hum(20, [(10, 11)], rate=16000, tone=3000, db=-10, noise=-70)
assert rushes(whistle) == [], "one pitch, however loud"
assert len(rushes(rush(rush(quiet, 9, db=-5, secs=0.1, fall=0), 10))) == 1, "a bang before it doesn't hide it"
assert len(rushes(rush(hum(20, [], rate=16000, noise=-45), 10))) == 1, "nor does rain"


def told(x: np.ndarray, reconnect: float | None = None, **cfg) -> list:
    """What an Ear says of sound at 16 kHz, timed from its start."""
    import av

    out, n = [], 1024
    ear = sounds.Ear(CFG | {"at_least": 2.5, "whoosh": -40} | cfg, lambda what, at, *more: out.append((what, at, *more)))
    for i in range(0, len(x) - n + 1, n):
        f = av.AudioFrame.from_ndarray((x[i:i + n] * 32767).clip(-32768, 32767).astype("<i2")[None], format="s16", layout="mono")
        f.sample_rate = 16000
        if reconnect and i / 16000 <= reconnect < (i + n) / 16000:
            ear(i / 16000, None)
        ear((i + n) / 16000, f)
    return out


def ran(events: list) -> list:
    return [(round(e[1]), round(e[2])) for e in events if e[0] == "run"]


both = rush(hum(60, [(20, 25)], rate=16000), 25)
got = told(both)
assert [e[0] for e in got] == ["on", "off", "run"] and ran(got) == [(20, 5)] and got[2][5] > -40, ("hum, then rush: one run", got)
FAINT = -52  # a hum too faint to count
got = told(rush(hum(60, [(20, 25)], rate=16000, db=FAINT), 25))
assert [e[0] for e in got] == ["on", "off", "run"] and ran(got) == [(20, 5)] and got[2][3] is None, ("a rush after a faint hum is a run too", got)
assert told(hum(60, [(20, 25)], rate=16000, db=FAINT)) == [], "which that hum alone isn't"
got = told(rush(hum(60, [], rate=16000), 25))
assert [e[0] for e in got] == ["maybe"] and abs(got[0][1] - 25) < 0.3, ("a rush out of nowhere may only be someone at work", got)
got = told(rush(rush(hum(90, [(20, 24)], rate=16000) + hum(90, [(60, 64)], rate=16000, db=FAINT, noise=-90), 24), 64))
assert ran(got) == [(20, 4), (60, 4)], ("it takes as long as the last one heard whole", got)
got = told(hum(60, [(20, 25)], rate=16000))
assert [e[0] for e in got] == ["on", "off", "run"] and ran(got) == [(20, 5)] and got[2][5] is None, ("and so is a hum that ends without one", got)
got = told(rush(rush(hum(90, [(20, 80)], rate=16000), 40), 60))
assert len(ran(got)) == 2 and [e[0] for e in got].count("on") == 1, ("another machine humming all along doesn't hide them", got)
assert len(ran(told(rush(rush(hum(60, [(20, 28)], rate=16000, db=FAINT), 25), 27.5)))) == 1, "a rush that splutters is one run"
got = told(both, reconnect=27)
assert len(ran(got)) == 1, ("the feed reconnecting doesn't lose one", got)
assert [e[0] for e in told(both, whoosh=None)] == ["on", "off", "run"] and len(told(both, whoosh=None)[2]) == 5, "without the setting, its hum is all there is"

# a listener that fails is dropped, and the camera's pictures keep coming
with tempfile.TemporaryDirectory() as d:
    wav, mp4 = str(Path(d, "a.wav")), str(Path(d, "a.mp4"))
    with wave.open(wav, "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(16000)
        w.writeframes((hum(40, [(20, 24.5)], rate=16000) * 32767).astype("<i2").tobytes())
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=c=gray:s=320x240:r=10:d=40", "-i", wav, "-c:v", "libx264",
                    "-g", "40", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "32k", "-shortest", mp4], check=True)
    said, calls = [], []

    def broken(now, frame):
        calls.append(frame)
        raise ValueError("no")

    ear = sounds.Ear(CFG, lambda what, at, *more: said.append((what, at, *more)))
    ears = [broken, ear]
    feed = rolling.Feed("test", lambda: mp4, ears).start()
    end = time.time() + 20
    while time.time() < end and not any(x[0] == "run" for x in said):
        time.sleep(0.05)
    feed.stop()
    assert [x[0] for x in said[:4]] == ["off", "on", "off", "run"] and abs(said[3][2] - 4.5) < 0.4, said
    assert len(calls) == 1 and ears == [ear], "the broken one was dropped"
    assert feed.covers(time.time()), "pictures held all the while"
    assert time.time() - ear.heard < 20
    assert [round(x) for x in sounds.runs({"camera": "x", **CFG}, mp4)[0]][:3] in ([20, 4, -33], [20, 5, -33]), "and from a recording"

# a microphone switched off sends pure silence
import av  # noqa: E402

ear = sounds.Ear(CFG, lambda *a: None)
f = av.AudioFrame.from_ndarray(np.zeros((1, 1600), np.int16), format="s16", layout="mono")
f.sample_rate = 16000
ear(time.time(), f)
assert ear.heard == 0, "silence isn't hearing"



async def in_home_assistant() -> None:
    """The two sensors follow what the listener says, and say nothing when there's no sound."""
    import logging
    from types import SimpleNamespace

    from homeassistant import loader
    from homeassistant.bootstrap import async_load_base_functionality
    from homeassistant.config_entries import ConfigEntries
    from homeassistant.core import HomeAssistant, callback
    from homeassistant.helpers.dispatcher import async_dispatcher_send
    from homeassistant.helpers.entity_component import EntityComponent

    with tempfile.TemporaryDirectory() as conf:
        Path(conf, "camera_alerts.yaml").write_text("sounds:\n  fan: {camera: Shed, tone: 120, name: Shed fan}\n")
        hass = HomeAssistant(conf)
        loader.async_setup(hass)
        hass.config_entries = ConfigEntries(hass, {})
        await async_load_base_functionality(hass)
        api = SimpleNamespace(channels=[3], camera_name=lambda ch: "Shed")
        entry = SimpleNamespace(runtime_data=SimpleNamespace(host=SimpleNamespace(api=api, unique_id="nvr")))
        for domain, made in (("binary_sensor", sounds.async_running_sensors), ("sensor", sounds.async_run_sensors)):
            await EntityComponent(logging.getLogger(domain), domain, hass).async_add_entities(await made(hass, entry))

        async def say(what, at=0, *run):
            async_dispatcher_send(hass, f"{sounds.SIGNAL}_fan", what, at, *run)
            await hass.async_block_till_done()
            return hass.states.get("binary_sensor.fan").state, hass.states.get("sensor.fan_runs")

        async def state_in(secs):
            await asyncio.sleep(secs)
            return hass.states.get("binary_sensor.fan").state

        assert hass.states.get("binary_sensor.fan").state == "unavailable", "until sound comes"
        assert hass.states.get("binary_sensor.fan").attributes["friendly_name"] == "Shed fan"
        assert (await say("hearing"))[0] == "off" and (await say("off"))[0] == "off"
        # it ran for 1.2s: heard 1s after it started, and that it stopped 0.2s after it did
        start = time.time() - 1
        assert (await say("on", start))[0] == "on" and (await say("hearing"))[0] == "on"
        on = hass.states.get("binary_sensor.fan").last_changed
        await asyncio.sleep(0.4)
        assert (await say("off", start + 1.2))[0] == "on" and (await say("off", time.time()))[0] == "on", "off as late as the on was"
        assert await state_in(1) == "off"
        ran = (hass.states.get("binary_sensor.fan").last_changed - on).total_seconds()
        assert abs(ran - 1.2) < 0.1, ("the history shows how long it ran", ran)
        # started again before the last run's off was due
        await say("on", time.time() - 1)
        await say("off", time.time())
        await say("off", time.time())  # the camera's feed reconnecting
        seen = []
        stop = hass.bus.async_listen("state_changed", callback(lambda e: seen.append(e.data["new_state"].state)))
        await say("on", time.time() - 0.1)
        assert seen == ["off", "on"] and await state_in(1.2) == "on", ("two runs, and the first one's off doesn't end the second", seen)
        stop()
        # it only dipped: told off, then on again from the same start
        start = time.time() - 0.5
        await say("off", time.time())
        await state_in(1.2)
        await say("on", start)
        seen.clear()
        stop = hass.bus.async_listen("state_changed", callback(lambda e: seen.append(e.data["new_state"].state)))
        await say("off", time.time())
        await say("on", start)
        assert await state_in(1) == "on" and seen == [], ("one run doesn't show as two", seen)
        stop()
        await say("off", time.time() - 60)
        assert await state_in(0.05) == "off", "news from long ago is told at once"
        before = hass.states.get("binary_sensor.fan")
        await say("maybe", 1_000_000)
        now = hass.states.get("binary_sensor.fan")
        assert now.attributes["maybe"].startswith("1970-01-12T13:46:40") and now.last_changed == before.last_changed and now.state == before.state, now
        _, n = await say("run", 1_000_000, 4.04, -33.2, 25)
        assert n.state == "1" and n.attributes["seconds"] == 4.0 and n.attributes["loudness"] == -33 and n.attributes["gap"] is None, n
        _, n = await say("run", 1_000_090, 4.1, -33.2, 25)
        assert n.state == "2" and n.attributes["gap"] == 90 and n.attributes["last_run"].startswith("1970-01-12T13:48:10"), n
        await say("on", time.time() - 0.5)
        assert (await say("deaf"))[0] == "unavailable" and (await say("hearing"))[0] == "off", "a run cut off by silence is over"
        await say("on", time.time() - 0.5)
        await say("off", time.time())
        assert (await say("deaf"))[0] == "unavailable" and await state_in(0.7) == "unavailable", "and so is one about to end"
        await say("hearing")
        _, n = await say("run", 1_000_270, 4.1, -33.2, 25)
        assert n.state == "3" and n.attributes["gap"] is None, ("one may have been missed while there was no sound", n)
        _, n = await say("run", 1_000_360, 4.1, -33.2, 25)
        assert n.attributes["gap"] == 90, n
        assert "whoosh" not in n.attributes
        _, n = await say("run", 1_000_450, 5.0, None, None, -31.6)
        assert n.attributes["loudness"] is None and n.attributes["whoosh"] == -32 and n.attributes["gap"] == 90, n
        await hass.async_stop(force=True)


asyncio.run(in_home_assistant())

names = {"garage": 0, "shed": 3}
assert sounds.errors({}, names) == [] and sounds.errors({"sounds": {"fan": {"camera": "Shed", "tone": 120}}}, names) == []
errs = sounds.errors({"sounds": {"My Fan": {"camera": "Attic", "tone": True}}}, names)
assert sounds.errors({"sounds": {"fan": {"camera": "Shed", "tone": 120, "whoosh": -36}}}, names) == []
assert sounds.errors({"sounds": {"fan": {"camera": "Shed", "tone": 120, "whoosh": 5}}}, names) == ["sounds: fan: whoosh is a number from -100 to 0"]
assert len(errs) == 3 and "lower-case" in errs[0] and "no camera called Attic" in errs[1] and "tone is a number" in errs[2], errs
print("sounds: ok")
