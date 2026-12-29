"""Described alerts on a real Home Assistant event bus, with the NVR, keyframes, model and phones faked. Free.

  uv run --no-project --python 3.14 --with homeassistant==2026.12.2 --with reolink-aio==0.23.3 \
      --with numpy --with av --with PyTurboJPEG --with ha-ffmpeg python custom_components/test_pushes.py
Its PARTS each start afresh, side by side; name one to run it alone.
A real bus runs a handler not marked @callback in a worker thread: a fake one hid that, and no alert went out.
"""
import asyncio
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

import av

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from homeassistant.core import HomeAssistant, SupportsResponse  # noqa: E402
from homeassistant.helpers import entity_registry as er  # noqa: E402
from homeassistant.util import dt as dt_util  # noqa: E402

from custom_components.reolink import alert_frames, media_source, prefs, pushes, rolling  # noqa: E402

SETTINGS = """
dashboard: cams/0
describer: {describer}
cooldown: 0
views:
  door: {{camera: Doorbell, watch: [visitor]}}
  street: {{camera: doorbell, watch: {{vehicle: 1}}}}
  yard: {{camera: Yard, watch: {{person: 1, vehicle: 1, motion: 0}}}}
  spot: {{camera: Doorbell, name: Our spot, box: [0, 0.5, 0.5, 1], watch: {{vehicle: 1}}, events: {{
    moved: {{name: Something moved in our spot}}, parks: {{name: A car parks in our spot, ask: "Parking here?"}}}}}}
  pets: {{camera: Yard, watch: {{animal: 1}}, events: {{rat: {{name: Rat, from: animal, ask: "A rat?"}},
    bug: {{name: Bugs, from: animal, ask: "A bug?", silence: true}}}}}}
  attic: {{camera: Attic, watch: {{person: 2, animal: 2, motion: 2}}, every_motion: true}}
  porch: {{camera: Porch, watch: {{visitor: 0, animal: 1, motion: 0}}, events: {{courier: {{name: Courier, from: visitor, ask: "A courier?"}}}}}}
  gate: {{camera: Gate, watch: {{visitor: 0, person: 2, motion: 2}}, every_motion: true, events: {{
    parcel: {{name: Parcel, from: person, ask: "A parcel?"}}}}}}
thresholds: {{sure: 0.5, maybe: 0.3}}
"""
BOX = """import json, pathlib, sys
yes = pathlib.Path(sys.argv[0]).with_name("answer").read_text() == "yes"
print(json.dumps({"yes": {"parks": yes}, "p": {"parks": 0.9 if yes else 0.1}}))
"""
DESCRIBER = """import json, pathlib, sys, time
ev = [a.split("=")[1].split(",") for a in sys.argv if a.startswith("--events=")]
args = [a for a in sys.argv if not a.startswith("--events=")]
rat = float(pathlib.Path(sys.argv[0]).with_name("rat").read_text())
pathlib.Path(sys.argv[0]).with_name("asked").write_text(",".join(ev[0] if ev else []))
pathlib.Path(sys.argv[0]).with_name("files").write_text(" ".join(args[5:]))
seen = pathlib.Path(sys.argv[0]).with_name("seen")
nothing = pathlib.Path(sys.argv[0]).with_name("nothing").exists()
time.sleep(2.5 if pathlib.Path(sys.argv[0]).with_name("slow").exists() else 0)
print(json.dumps({"text": "A man is " + args[4] + " here.", "seen": json.loads(seen.read_text()) if seen.exists() else {"person": "yes"},
                  "nothing": nothing}
                 | ({"events": {k: rat for k in ev[0]}} if ev else {})))
"""


async def main(part: str) -> None:
    with tempfile.TemporaryDirectory() as d:
        Path(d, "describe.py").write_text(DESCRIBER)
        Path(d, "box.py").write_text(BOX)
        Path(d, "answer").write_text("no")
        Path(d, "rat").write_text("0")
        Path(d, "camera_alerts.yaml").write_text(SETTINGS.format(describer=Path(d, "describe.py")))
        hass = HomeAssistant(d)
        snaps: list = []
        camera = {"slow": 0.0, "lock": asyncio.Lock()}

        async def snapshot(ch, stream):  # the live picture, as the NVR hands it out: one at a time
            async with camera["lock"]:
                await asyncio.sleep(camera["slow"])
                snaps.append((ch, stream))
            return b"jpeg%d" % len(snaps)
        api = SimpleNamespace(channels=[1, 2, 3, 4, 5], is_nvr=True, supported=lambda ch, f: True, camera_uid=lambda ch: f"UID{ch}",
                              camera_name=lambda ch: {1: "Yard", 2: "Attic", 3: "Porch", 4: "Gate", 5: "Doorbell"}[ch], get_snapshot=snapshot,
                              ai_supported=lambda ch, t: True, is_doorbell=lambda ch: ch in (3, 4, 5))
        listed: list = []

        async def request_vod_files(ch, since, end, **kwargs):  # the NVR's list of a day's recordings
            listed.append((ch, since.date()))
            await asyncio.sleep(0.05)
            return None, []
        api.request_vod_files = request_vod_files
        media_source.get_host = lambda hass, entry_id: entry.runtime_data.host
        media_source.ALERT_LISTED = 0
        entry = SimpleNamespace(entry_id="nvr", runtime_data=SimpleNamespace(host=SimpleNamespace(unique_id="NVR", api=api)),
                                async_create_background_task=lambda hass, coro, name: hass.async_create_background_task(coro, name),
                                async_on_unload=lambda f: None)
        ids = {("binary_sensor", "NVR_UID5_visitor"): "binary_sensor.door_visitor",
               ("binary_sensor", "NVR_UID5_vehicle"): "binary_sensor.door_vehicle",
               ("binary_sensor", "NVR_UID1_person"): "binary_sensor.yard_person",
               ("binary_sensor", "NVR_UID1_vehicle"): "binary_sensor.yard_vehicle",
               ("binary_sensor", "NVR_UID1_motion"): "binary_sensor.yard_motion",
               ("binary_sensor", "NVR_UID1_pet"): "binary_sensor.yard_animal",
               ("binary_sensor", "NVR_UID2_motion"): "binary_sensor.attic_motion",
               ("binary_sensor", "NVR_UID3_visitor"): "binary_sensor.porch_visitor",
               ("binary_sensor", "NVR_UID3_motion"): "binary_sensor.porch_motion",
               ("binary_sensor", "NVR_UID3_pet"): "binary_sensor.porch_animal",
               ("binary_sensor", "NVR_UID4_visitor"): "binary_sensor.gate_visitor",
               ("binary_sensor", "NVR_UID4_person"): "binary_sensor.gate_person",
               ("binary_sensor", "NVR_UID2_pet"): "binary_sensor.attic_animal",
               ("binary_sensor", "NVR_UID2_person"): "binary_sensor.attic_person",
               ("sensor", "NVR_UID2_day_night_state"): "sensor.attic_day_night_state",
               ("camera", "NVR_UID1_sub"): "camera.yard_fluent"}
        er.async_get = lambda hass: SimpleNamespace(async_get_entity_id=lambda dom, plat, uid: ids.get((dom, uid)))

        calls: list = []

        def service(name, reply=None):
            def handle(call):
                calls.append((name, dict(call.data)))
                return reply(call) if reply else None
            return handle
        only = SupportsResponse.ONLY
        hass.services.async_register("reolink", "tuning_verdict", service("verdict", lambda c: {"tuned": True, "judge": False}), supports_response=only)
        hass.services.async_register("reolink", "keep_description", service("keep"))
        hass.services.async_register("notify", "mobile_app_pocket", service("app"))
        asked = []

        spot = {"picked": set(), "shown": set()}
        recorded = {"files": [str(Path(d, "r1.jpg"))], "best": str(Path(d, "r1.jpg")), "scores": [0.0, 0.2], "times": [1.0]}
        looked = []

        async def box_frames(hass, ch, start, end, box):  # the recording, as the NVR hands it out (#45)
            looked.append((ch, round((end - start).total_seconds()), box))
            return recorded
        alert_frames.box_frames = box_frames
        pushes.LAG = pushes.OVERLAP = 0
        held = []

        async def start_feeds(hass, host):  # no camera streams here: boxes fall back to the recording
            held.append(host)
            return []
        alert_frames.start_feeds = start_feeds

        before, early = [], {"files": []}

        def held_frames(ch, t0, t1, pictures):  # the camera's last minute in memory (#67)
            before.append((ch, round(t1 - t0, 3), pictures))
            return early["files"]
        alert_frames.held_frames = held_frames

        mine = {"pace": "all", "level": "normal", "ring": "critical"}

        async def targets(hass, view, kind, at):  # someone ticked the bell, people, motion and street cars; not yard cars
            asked.append((view["key"], kind))
            me = {"me": [prefs.Push(0, mine["pace"], mine["ring" if kind == "doorbell" else "level"])]}
            if view["key"] in ("spot", "pets", "attic", "gate"):
                return me if kind in spot["picked"] else {}
            return {} if (view["key"], kind) == ("yard", "vehicle") else me
        prefs.async_pushers = targets
        prefs.phones = lambda hass, who: {"mobile_app_pocket": who["me"]} if who else {}

        async def names(hass, uids):
            return sorted(uids)
        prefs.async_names = names

        async def shown(hass, view):
            return spot["shown"] if view["key"] in ("spot", "pets") else set()
        prefs.async_shown = shown
        stored = {}  # each person's saved groups, as far as silencing (bugs) goes
        prefs._store = lambda hass: SimpleNamespace(async_load=lambda: asyncio.sleep(0, stored))

        async def quiet(hass, view, kind):
            return "nobody"
        prefs.async_quiet = quiet
        clocks = []  # the visits' clocks (#65): set to 0 above, so each detection alerts until the end
        real = pushes.Visits
        pushes.Visits = lambda lull: clocks.append(real(lull)) or clocks[-1]
        pushes.async_setup_pushes(hass, entry)
        for _ in range(100):  # setup is a background task, which async_block_till_done doesn't wait for
            if hass.bus.async_listeners().get("state_changed"):
                break
            await asyncio.sleep(0.05)

        async def fire(eid, wait):
            """Calls made within `wait` seconds, returning as soon as the alert's last step (keep) is done."""
            calls.clear()
            snaps.clear()
            hass.states.async_set(eid, "off")
            await hass.async_block_till_done()
            hass.states.async_set(eid, "on")
            for _ in range(int(wait * 20)):
                if any(n == "keep" for n, _ in calls):
                    break
                await asyncio.sleep(0.05)
            return list(calls)

        if part == "false alarms":
            # Silence false alarms (#78): what the AI is sure was nothing reaches only those who ask for them
            async def nothing_run(eid="binary_sensor.yard_person", nothing=True):
                Path(d, "nothing").touch() if nothing else Path(d, "nothing").unlink(missing_ok=True)
                got = await fire(eid, 15)
                return [n for n, _ in got], next(c["why"]["alert"] for n, c in got if n == "keep")
            stored["me"] = {"groups": [{"name": "saved before #78", "views": ["yard"]}]}
            assert await nothing_run() == (["verdict", "keep"], "nothing"), "silenced, still judged and kept for the card"
            assert await nothing_run("binary_sensor.door_visitor") == (["verdict", "app", "keep"], "sent"), "a ring always comes through"
            assert await nothing_run(nothing=False) == (["verdict", "app", "keep"], "sent"), "not sure: pushed"
            stored["me"]["groups"][0]["false_alarms"] = True
            assert await nothing_run() == (["verdict", "app", "keep"], "sent"), "this group asks for them"
            stored["me"]["groups"][0].pop("false_alarms")

            # ... and never holds back someone real: not as the same visit, nor as part of a burst
            await asyncio.sleep(3)  # quiet
            clocks[0].lull = 3
            assert await nothing_run() == (["verdict", "keep"], "nothing")
            assert await nothing_run(nothing=False) == (["verdict", "app", "keep"], "sent"), "right after it, inside the visit's lull"
            assert await fire("binary_sensor.yard_person", 0.5) == [], "a real one does open a visit"
            await asyncio.sleep(3.2)
            clocks[0].lull, mine["pace"] = 0, "first"
            burst = prefs.PACES["first"]
            prefs.PACES["first"] = (2, 6)  # quiet until 6 seconds without a detection
            assert [(await nothing_run(nothing=False))[1] for _ in range(3)] == ["sent", "sent", "burst"]
            for _ in range(3):  # an empty attic, all through the quiet seconds
                assert (await nothing_run())[1] == "nothing"
                await asyncio.sleep(1)
            assert (await nothing_run(nothing=False))[1] == "sent", "a burst isn't kept going by false alarms"
            prefs.PACES["first"], mine["pace"] = burst, "all"

            # ... nor by being looked at when someone comes: after its pictures, theirs is the next look
            async def during(after):
                Path(d, "nothing").touch()
                Path(d, "slow").touch()
                calls.clear()
                for eid in ("binary_sensor.yard_person", "binary_sensor.yard_vehicle"):
                    hass.states.async_set(eid, "off")
                await hass.async_block_till_done()
                hass.states.async_set("binary_sensor.yard_person", "on")
                await asyncio.sleep(after)
                Path(d, "nothing").unlink() if after > 1 else None
                hass.states.async_set("binary_sensor.yard_person", "off")
                await hass.async_block_till_done()
                hass.states.async_set("binary_sensor.yard_person", "on")
                await asyncio.sleep(9)
                Path(d, "slow").unlink()
                return [c["why"]["alert"] for n, c in calls if n == "keep"]
            assert await during(0.5) == ["nothing"], "in its pictures: one look"
            assert await during(3.0) == ["nothing", "sent"], "after them: its own look"

        if part == "rings":
            # A ring never waits for, or loses to, another alert from its view (#79)
            def turn(eid, to="on"):
                hass.states.async_set(eid, to)

            async def together(*events, wait=12):
                """Each (seconds in, sensor) comes on; (kind, seconds in, picture's bytes) of what's sent, in order."""
                calls.clear()
                snaps.clear()
                for _, eid in events:
                    turn(eid, "off")
                await hass.async_block_till_done()
                t0, sent = time.monotonic(), []
                for at, eid in events:
                    await asyncio.sleep(max(0, t0 + at - time.monotonic()))
                    turn(eid, "off")
                    await hass.async_block_till_done()
                    turn(eid)
                while time.monotonic() - t0 < wait and len(sent) < len(events):
                    await asyncio.sleep(0.05)
                    for _, c in [c for c in calls if c[0] == "app"][len(sent):]:
                        shot = Path(hass.config.path("alert-pictures", c["data"]["image"].rsplit("/", 1)[1])).read_bytes()
                        sent.append((c["message"].split()[3], time.monotonic() - t0, shot))
                await asyncio.sleep(0.3)
                assert len([c for c in calls if c[0] == "app"]) == len(sent), "nothing more is sent"
                return sent
            Path(d, "slow").touch()  # the describer takes 2.5 s
            alone = (await together((0, "binary_sensor.porch_visitor")))[0][1]
            sent = await together((0, "binary_sensor.porch_motion"), (1.2, "binary_sensor.porch_visitor"))
            assert sorted(k for k, *_ in sent) == ["Motion", "Visitor"], ("a ring while motion is being described", sent)
            rang = next(t for k, t, _ in sent if k == "Visitor") - 1.2
            assert rang < alone + 1, f"the ring waited: {rang:.1f}s, {alone:.1f}s on its own"
            sent = {k: shot for k, _, shot in await together((0, "binary_sensor.porch_animal"), (0.6, "binary_sensor.porch_visitor"))}
            assert set(sent) == {"Animal", "Visitor"} and sent["Animal"] == b"jpeg1" != sent["Visitor"], \
                f"each alert keeps its own pictures: {sent}"
            assert [k for k, *_ in await together((0, "binary_sensor.porch_visitor"), (1.2, "binary_sensor.porch_visitor"))] \
                == ["Visitor"] * 2, "a second ring too"
            got = await together((0, "binary_sensor.porch_motion"), (1.2, "binary_sensor.porch_visitor"),
                                 (3.1, "binary_sensor.porch_animal"), wait=6)
            assert [k for k, *_ in got] == ["Motion", "Visitor"], ("one alert's end doesn't open the view while the ring's is going", got)
            Path(d, "slow").unlink()

            # Where the AI decides what each motion was (#63), a ring is still a ring, whoever it sees
            Path(d, "seen").write_text(json.dumps({"person": "yes", "vehicle": "no", "animal": "no"}))
            for picked in ({"doorbell"}, {"person"}, {"doorbell", "person"}):
                spot["picked"] = picked
                got = await fire("binary_sensor.gate_visitor", 15)
                assert [n for n, _ in got].count("app") == 1, (f"picked {picked}", got)

            # ... and always comes through, however few alerts its group gets (#86)
            async def alerts(eid, times=1):
                return [[n for n, _ in await fire(eid, 15)].count("app") for _ in range(times)]
            burst, mine["pace"] = prefs.PACES["first"], "first"
            prefs.PACES["first"] = (2, 7)  # two alerts, then quiet until 7 seconds without a detection
            assert await alerts("binary_sensor.gate_visitor", 3) == [1] * 3
            got = await alerts("binary_sensor.gate_person", 3)
            assert got == [1, 1, 0], ("rings used none of the two up", got, calls)
            t0 = time.monotonic()
            while time.monotonic() - t0 < 7:
                assert await alerts("binary_sensor.gate_visitor") == [1], "a ring in the quiet"
                await asyncio.sleep(1)
            assert await alerts("binary_sensor.gate_person", 3) == [1, 1, 0], "nor made the quiet last longer"
            Path(d, "rat").write_text("0.9")  # sure yes to the views' own events, which the group picks too
            spot["picked"] = {"doorbell", "gate.parcel"}
            assert await alerts("binary_sensor.gate_visitor") == [1], "a ring with a parcel"
            assert await alerts("binary_sensor.porch_visitor") == [1], "a courier's ring"
            spot["picked"] = {"person", "gate.parcel"}
            assert await alerts("binary_sensor.gate_visitor") == [0], "without the doorbell picked, it's one more person"
            prefs.PACES["first"], mine["pace"] = burst, "all"

            # How hard it reaches the phone (#59): a ring as its own setting says, whatever was seen with it
            async def level(eid, *picked):
                spot["picked"] = set(picked)
                return [c["data"]["push"]["interruption-level"] for n, c in await fire(eid, 15) if n == "app"]
            assert await level("binary_sensor.gate_person", "person") == ["active"]
            assert await level("binary_sensor.gate_visitor", "doorbell", "person") == ["critical"], "someone seen at a ring"
            assert await level("binary_sensor.gate_visitor", "doorbell", "gate.parcel") == ["critical"], "a parcel, at a ring"
            assert await level("binary_sensor.porch_visitor") == ["critical"], "a courier's ring"
            assert await level("binary_sensor.gate_visitor", "person") == ["active"], "without the doorbell picked, it's one more person"
            assert await level("binary_sensor.porch_animal") == ["active"], "an animal at the door isn't a ring"
            mine |= {"level": "urgent", "ring": "quiet"}
            assert await level("binary_sensor.porch_animal") == ["time-sensitive"]
            Path(d, "rat").write_text("0")
            assert await level("binary_sensor.porch_visitor") == ["passive"], "turned down on purpose"
            Path(d, "seen").unlink()

        if part == "alerts":
            got = await fire("binary_sensor.door_visitor", 15)
            assert [n for n, _ in got] == ["verdict", "app", "keep"] and snaps == [(5, "main")], ("watch 0: one picture, at once", got, snaps)
            app = got[1][1]
            assert asked[-1] == ("door", "doorbell") and app["title"] == "Door" and app["message"] == "A man is Visitor here.", app
            assert app["data"]["image"].startswith("/api/reolink/alert-picture/door-") and "url" not in app["data"], app  # no live page here
            assert Path(hass.config.path("alert-pictures", app["data"]["image"].rsplit("/", 1)[1])).is_file(), "kept outside www (#58)"
            assert got[2][1]["why"] == {"view": "door", "kind": "doorbell", "look": "described", "to": ["me"], "alert": "sent"}, \
                "the card can tell why (#24)"

            prefs.async_pushers = None  # broken lookup: no alert (unpushed.py describes it, if anything)
            assert await fire("binary_sensor.door_visitor", 0.5) == [] and snaps == []
            prefs.async_pushers = targets

            # Just the first few (#34): two alerts, then the burst goes on described but silent
            mine["pace"] = "first"
            sent = [[n for n, _ in await fire("binary_sensor.yard_person", 15)] for _ in range(3)]
            assert sent == [["verdict", "app", "keep"]] * 2 + [["verdict", "keep"]], sent
            assert "app" in [n for n, _ in await fire("binary_sensor.door_visitor", 15)], "but a ring comes through (#86)"
            mine["pace"] = "all"

            assert await fire("binary_sensor.yard_vehicle", 0.5) == [], "nobody ticked it: left to unpushed.py"
            assert asked[-1] == ("yard", "vehicle")

            got = await fire("binary_sensor.door_vehicle", 15)
            assert ("street", "vehicle") in asked[-3:] and ("door", "vehicle") not in asked, "the doorbell's cars are the street view's"
            assert snaps == [(5, "main")] * pushes.MAX_FRAMES, "a second of live picture, never the NVR's recordings"
            assert [n for n, _ in got] == ["verdict", "app", "keep"], "pictures over time: the car can be judged"
            assert got[1][1]["title"] == "Street" and got[1][1]["message"] == "A man is Vehicle here.", got

            # The seconds before the detection go first (#67), when the camera's last minute holds them
            assert before[-1] == (5, pushes.PRE, pushes.LEAD), before[-1]
            assert "early" not in Path(d, "files").read_text(), "not held: the live ones alone"
            early["files"] = [str(Path(d, f"early{i}.jpg")) for i in range(pushes.LEAD)]
            for f in early["files"]:
                Path(f).write_bytes(b"early")
            got = await fire("binary_sensor.door_vehicle", 15)
            sent = Path(d, "files").read_text().split()
            assert sent[:pushes.LEAD] == early["files"] and len(sent) == pushes.LEAD + pushes.MAX_FRAMES <= 16, sent
            picture = Path(hass.config.path("alert-pictures", got[1][1]["data"]["image"].rsplit("/", 1)[1]))
            assert picture.read_bytes() == b"jpeg1", "the phone's picture is still the live one"
            looks = len(before)
            await fire("binary_sensor.door_visitor", 15)
            assert len(before) == looks and "early" not in Path(d, "files").read_text(), "a ring never waits for them"
            early["files"] = []

            # A slow camera: the watch still ends on time, with the pictures that came
            snaps.clear()
            camera["slow"], pushes.LATE = 0.6, 0.5
            t0 = asyncio.get_running_loop().time()
            got = await fire("binary_sensor.door_vehicle", 15)
            took = asyncio.get_running_loop().time() - t0
            assert 1 <= len(snaps) < pushes.MAX_FRAMES and [n for n, _ in got] == ["verdict", "app", "keep"], (snaps, got)
            assert took < 1 + 0.5 + 1, f"the watch ran over: {took:.1f}s"
            camera["slow"] = 0.0

        # A box's events (#39, #47): looked for in its recording (#45); a no alerts nobody, a yes alerts as the event
        async def box_run(answer, wait=15, after=1.5):
            Path(d, "answer").write_text(answer)
            await fire("binary_sensor.door_vehicle", wait)
            await asyncio.sleep(after)  # the box's watch and question run beside the street's alert
            spot_apps = [c["message"] for n, c in calls if n == "app" and c["title"] == "Our spot"]
            return spot_apps, [c["event"] for n, c in calls if n == "keep" and "event" in c]

        def box_why():
            return next(c["why"] for n, c in calls if n == "keep" and c.get("why", {}).get("view") == "spot")

        if part == "boxes and kinds":
            spot["picked"] = {"spot.parks"}
            assert await box_run("no") == ([], []) and [n for n, _ in calls] == ["verdict", "app", "keep", "keep"], calls
            assert box_why() == {"view": "spot", "kind": "vehicle", "box": "changed", "asked": "asked", "checked": ["spot.parks"]}
            assert await box_run("yes") == (["A car parks in our spot"], ["spot.parks"]), calls
            assert box_why()["to"] == ["me"]
            assert [n for n, _ in calls].count("verdict") == 1, "only the camera's own view tunes"
            assert looked[-1] == (5, pushes.PRE + 2, [0, 0.5, 0.5, 1]), "from before the detection, never the live picture"
            assert len(held) == 1, "the cameras' feeds are opened once"

            spot["picked"] = {"spot.parks", "spot.moved"}
            assert await box_run("no") == (["Something moved in our spot"], ["spot.moved"]), "the free one: the box changed"
            assert await box_run("yes") == (["A car parks in our spot"], ["spot.parks", "spot.moved"]), \
                "one push each, the asked event first; both on the clip"

            spot["picked"], spot["shown"] = set(), {"spot.moved"}
            assert await box_run("yes") == ([], ["spot.moved"]), "in someone's feed only: kept, never pushed, nothing asked"

            # The camera's one feed holds the moment (#87): looked for there, never in the recording
            clip = str(Path(d, "clip.mp4"))
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=c=0x707070:s=640x480:r=10:d=12", "-vf",
                            "drawbox=x=iw/8:y=ih*5/8:w=iw/4:h=ih/4:c=0x202020:t=fill:enable='between(t,6,7)'", "-c:v", "libx264",
                            "-g", "40", "-pix_fmt", "yuv420p", clip], check=True)
            feed, alert_frames.FRAME_DIR = rolling.Feed("test", lambda: ""), Path(d, "held")
            with av.open(clip) as c:
                st = c.streams.video[0]
                feed.codec, came = (st.codec_context.name, bytes(st.codec_context.extradata), st.time_base), time.time() - 7
                for pk in c.demux(st):
                    if pk.size:
                        feed._hold(came + float(pk.pts * st.time_base), bytes(pk), pk.pts, pk.is_keyframe)
            alert_frames.FEEDS[5], recordings = feed, len(looked)
            spot["picked"], spot["shown"] = {"spot.parks"}, set()
            assert await box_run("yes", after=5) == (["A car parks in our spot"], ["spot.parks"]), calls
            assert len(looked) == recordings, "the recording wasn't asked for"
            sent = next(c["data"]["image"] for n, c in calls if n == "app" and c["title"] == "Our spot")
            with av.open(hass.config.path("alert-pictures", sent.rsplit("/", 1)[1])) as c:
                assert c.streams.video[0].codec_context.width == 640, "the phone's picture, from the same feed"
            del alert_frames.FEEDS[5]

            recorded = {"files": [], "best": None, "scores": [0.01], "times": []}
            spot["picked"], spot["shown"] = {"spot.parks", "spot.moved"}, set()
            assert await box_run("yes") == ([], []), "nothing changed in the box: not even asked"
            assert box_why()["box"] == "unchanged"
            spot["picked"] = set()

        # A whole camera's own kinds (#44): asked with the description, pushed to whoever picked them
        async def pets_run(rat, picked, shown=()):
            spot["picked"], spot["shown"] = set(picked), set(shown)
            Path(d, "rat").write_text(str(rat))
            Path(d, "asked").write_text("-")
            calls.clear()
            hass.states.async_set("binary_sensor.yard_animal", "off")
            await hass.async_block_till_done()
            hass.states.async_set("binary_sensor.yard_animal", "on")
            for _ in range(300):
                if any(n == "keep" and "why" in c for n, c in calls) or (not picked and not shown and asked[-1][0] == "pets"):
                    break
                await asyncio.sleep(0.05)
            await asyncio.sleep(0.1)
            why = next((c["why"] for n, c in calls if n == "keep" and "why" in c), None)
            return ([c["message"] for n, c in calls if n == "app"], [c["event"] for n, c in calls if n == "keep" and "event" in c],
                    why, Path(d, "asked").read_text())

        if part == "boxes and kinds":
            texts, evs, why, q = await pets_run(0.9, {"pets.rat"})
            assert (texts, evs, q) == (["Rat. A man is Animal here."], ["pets.rat"], "rat"), (texts, evs, q)
            assert why["checked"] == ["pets.rat"] and why["alert"] == "sent" and why["to"] == ["me"], why
            assert (await pets_run(0.4, {"pets.rat"}))[:2] == (["Maybe a rat. A man is Animal here."], ["pets.rat"]), "less sure"
            texts, evs, why, _ = await pets_run(0.1, {"pets.rat"})
            assert (texts, evs, why["alert"]) == ([], [], "nobody"), ("not a rat: no push to those who picked only rats", why)
            assert (await pets_run(0.1, {"pets.rat", "animal"}))[:2] == (["A man is Animal here."], []), "an animal still is one"
            assert (await pets_run(0.9, {"pets.rat", "animal"}))[:2] == (["Rat. A man is Animal here."], ["pets.rat"]), "one push"
            texts, evs, why, q = await pets_run(0.9, set(), {"pets.rat"})
            assert (texts, evs, q, why["alert"]) == ([], ["pets.rat"], "rat", "nobody"), "in a feed only: asked and kept, not pushed"
            assert (await pets_run(0.9, {"animal"}))[3] == "", "nobody picked rats: the describer isn't asked about them"
            assert (await pets_run(0.9, set()))[3] == "-" and not calls, "nobody picked anything: left to unpushed.py"

            # A kind people silence (bugs): a sure yes takes it out of Animals for those groups only
            stored["me"] = {"groups": [{"name": "G", "views": ["pets"], "feed": [], "push": ["animal"], "silence": ["pets.bug"]}]}
            texts, evs, why, q = await pets_run(0.9, {"animal"})
            assert (texts, evs, q, why["alert"], why["silenced"]) == ([], ["pets.bug"], "bug", "silenced", ["pets.bug"]), why
            assert (await pets_run(0.4, {"animal"}))[:2] == (["A man is Animal here."], []), "a maybe bug is still an animal"
            stored.clear()
            texts, evs, _, q = await pets_run(0.9, {"animal"})
            assert (texts, evs, q) == (["A man is Animal here."], [], ""), "nobody silences bugs: not asked, an animal"
            spot["picked"], spot["shown"] = set(), set()

        # Every motion looked at (#63): the AI's answer, not the camera's tag, decides who is pushed
        async def attic_run(eid, seen, picked, flip=False):
            spot["picked"] = set(picked)
            Path(d, "seen").write_text(json.dumps(seen))
            calls.clear()
            hass.states.async_set(eid, "off")
            await hass.async_block_till_done()
            hass.states.async_set(eid, "on")
            if flip:  # after the motion, like a light going off as someone leaves
                await asyncio.sleep(0.2)
                dn = hass.states.get("sensor.attic_day_night_state")
                hass.states.async_set("sensor.attic_day_night_state", "night" if dn and dn.state == "day" else "day")
            for _ in range(300):
                if any(n == "keep" and "why" in c for n, c in calls) and any(n == "verdict" for n, _ in calls):
                    break
                await asyncio.sleep(0.05)
            why = next(c["why"] for n, c in calls if n == "keep" and "why" in c)
            verdict = next((c for n, c in calls if n == "verdict"), None)
            return [c["message"] for n, c in calls if n == "app"], why, verdict

        if part == "motion and visits":
            pushes.FLIP = 0.5
            rat, empty = {"person": "no", "vehicle": "no", "animal": "yes"}, {"person": "no", "vehicle": "no", "animal": "no"}
            texts, why, verdict = await attic_run("binary_sensor.attic_motion", rat, {"animal"})
            assert texts == ["A man is Motion here."] and why["saw"] == ["animal"] and why["look"] == "described", why
            assert verdict["trigger"] == "Motion" and "flip" not in verdict, verdict
            texts, why, _ = await attic_run("binary_sensor.attic_motion", empty, {"animal"})
            assert (texts, why["saw"], why["alert"]) == ([], [], "nobody"), "nothing seen: no animal alert"
            texts, why, _ = await attic_run("binary_sensor.attic_person", rat, {"animal"})
            assert texts and why["saw"] == ["animal"], "the camera's person tag was wrong: still an animal alert"
            assert (await attic_run("binary_sensor.attic_motion", empty, {"motion"}))[0], "nothing seen: those who pick motion get it"
            texts, why, _ = await attic_run("binary_sensor.attic_motion", rat, set())
            assert texts == [] and why["saw"] == ["animal"], "nobody picks anything: still looked at, for the feed"
            assert (await attic_run("binary_sensor.attic_motion", empty, set(), flip=True))[2]["flip"] is True, "turned day or night"
            await asyncio.sleep(0.6)
            assert "flip" not in (await attic_run("binary_sensor.attic_motion", empty, set()))[2], "the switch was long before"
            spot["picked"] = set()
            Path(d, "seen").unlink()

            # One visit, one alert (#65): a view's kind alerts again only after 3 quiet seconds here
            assert clocks[0].lull == 0, "the house's cooldown, from the settings"
            clocks[0].lull = 3
            await asyncio.sleep(0.2)
            listed.clear()
            got = await fire("binary_sensor.yard_person", 15)
            assert [n for n, _ in got] == ["verdict", "app", "keep"], got
            await asyncio.sleep(0.2)
            page, _, sent = got[1][1]["data"]["url"].partition("&at=")
            assert page == "/cams/0?live=camera.yard_fluent" and 0 <= time.time() - int(sent) < 20, "and when it happened (#26)"
            assert listed == [(1, dt_util.now().date())], "the alert's recording is listed for whoever opens it late (#77)"
            listed.clear()
            assert await fire("binary_sensor.yard_person", 0.5) == [], "the person flickered: the same visit"
            assert await fire("binary_sensor.yard_person", 0.5) == [], "and again: it keeps the visit going"
            assert listed == [], "no alert, nothing asked of the NVR"
            at = dt_util.utcnow()
            await asyncio.gather(*(media_source.async_list_soon(hass, "nvr", 1, at) for _ in range(3)))
            assert len(listed) == 1, "an alert sent to several people asks once"
            got = await fire("binary_sensor.yard_motion", 15)
            assert [n for n, _ in got] == ["app", "keep"], ("another kind: its own clock", got)
            await asyncio.sleep(3.2)  # quiet
            assert [n for n, _ in await fire("binary_sensor.yard_person", 15)] == ["verdict", "app", "keep"], "a new visit, described"
            rings = [[n for n, _ in await fire("binary_sensor.door_visitor", 15)] for _ in range(2)]
            assert rings == [["verdict", "app", "keep"]] * 2, ("every ring alerts", rings)
            assert (await attic_run("binary_sensor.attic_motion", rat, {"animal"}))[0], "every motion: the first alerts"
            assert await fire("binary_sensor.attic_person", 0.5) == [], "the camera's person tag after it: the same visit"
            Path(d, "seen").unlink()
            spot["picked"], recorded = {"spot.parks"}, {"files": [str(Path(d, "r1.jpg"))], "best": None, "scores": [0.2], "times": [1.0]}
            assert await box_run("yes") == (["A car parks in our spot"], ["spot.parks"])
            assert await box_run("yes", 3) == ([], []), "a box's event: the next detection is the same visit"
            spot["picked"] = set()
            await asyncio.sleep(3.2)
            clocks[0].lull = 0

            got = await fire("binary_sensor.yard_motion", 15)
            assert [n for n, _ in got] == ["app", "keep"] and len(snaps) == 1, "motion: a picture for the phone, no model, no verdict"
            assert got[0][1]["message"] == "A man is Motion here." and "image" in got[0][1]["data"]

        await hass.async_stop(force=True)
    print(f"{part}: ok")


PARTS = ("alerts", "boxes and kinds", "motion and visits", "false alarms", "rings")
if sys.argv[1:]:
    asyncio.run(main(sys.argv[1]))
else:
    sys.exit(any([p.wait() for p in [subprocess.Popen([sys.executable, __file__, part]) for part in PARTS]]))
