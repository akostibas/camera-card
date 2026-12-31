---
name: listen-for-a-sound
description: Teach Home Assistant to hear when a machine runs (a sump pump, a fan, a compressor) through a camera's microphone, by working out its `sounds:` entry in camera_alerts.yaml from recordings. Use when someone wants to know when something in earshot of a camera is running, or when an entry misses runs or hears things that aren't there.
---

# Listen for a sound

Goal: a `sounds:` entry that finds every run of the machine and nothing else, checked on hours of the
household's own recordings. Its settings are explained in `alerts/example.yaml`.

**Only machines that hum at a steady pitch work.** Glass breaking, barking or knocking don't; say so and stop.

Recordings are private: keep them outside this repo, and delete them when you're done.

## 1. Get recordings

- One where the machine runs at a time someone is sure of. Ask; "about 3:09 this afternoon" is enough.
- Several hours of everything else, or lookalikes stay hidden: rain, people, cars, doors open and shut, day
  and night. Many recorders keep an hour or two every day whatever happens.

`bin/nvr-clip` saves any stretch the recorder kept. Fetch at most three at once. The sound is enough:
`ffmpeg -i clip.mp4 -vn -ac 1 clip.wav`.

## 2. Find its pitch

Draw the sound and look at it, zooming in on the run:

    ffmpeg -ss 30 -t 30 -i clip.wav -lavfi "showspectrumpic=s=1400x600:scale=log:fscale=lin:stop=600" look.png

A machine is a flat line that starts and stops at once. Rain and voices are smears, and a car is a line that
slides. Start with twice the mains frequency (120 Hz, or 100 on 50 Hz mains): nearly every motor hums there.
Pick the line that is there on every run, not the loudest on one. Others can vanish when a door opens.

## 3. See everything that might be it

Write a scratch settings file with a loose entry, and run the integration's own listener over every recording:

    sounds:
      pump: {camera: Garage, tone: 120, loudness: -100, stands_out: 12, sharp_edges: 6, at_least: 1.5}

    uv run --no-project --with av --with numpy --with pyyaml python custom_components/reolink/sounds.py scratch.yaml pump *.wav

Each line is a time, a length, how loud the hum was and how far it stood out.

## 4. Tell the machine from its lookalikes

- **Rhythm** is the best evidence without a log of real runs. A pump's gaps change smoothly: a gap twice
  its neighbours is a missed run, and one far too short is something else.
- **Draw** a few of the doubtful ones and compare them with a sure one.
- **Loudness** usually splits them: other motors hum at the same pitch, but further away. Put `loudness`
  midway between the quietest sure run and the loudest lookalike.

**If runs are missed because something drowns out the hum,** look for a second sign at the end of a run: water leaving a
pipe is a whoosh, a tall block from 2 to 7 kHz that starts at once and fades over a second. Set `whoosh` a few dB under the
faintest sure one (a loose entry with `whoosh: -60` prints how loud each is), and check it on hours with people working
nearby. A clear hum counts by itself, as a pump can stop without a whoosh; a whoosh needs a trace of hum before it, as
people clatter. With both, `loudness` can be stricter: the whoosh covers the faint runs.

Then tighten the rest from the example's values. Set `at_least` clearly under the shortest sure run.
Loosen a setting only if it brings back a real run; noise such as heavy rain lowers `stands_out`.

## 5. Check it on recordings you didn't tune on

Set some aside before step 3, and run the final entry on them once. Tell the person how many runs it found,
how many it missed by the rhythm, what it got wrong, and what you had no recording of (a machine stuck on,
for one). If they can set the machine off by hand, have them do it once the entry is live.

Add the entry in the card's Settings, Views setup tab, which checks it and starts listening within seconds.
