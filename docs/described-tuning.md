# Tuning described alerts

How to check a week of described alerts ("A man is leaving through the gate.") against what the
cameras saw, and change a view's questions and bars until they say the right thing. The settings'
shape is in [`alerts/example.yaml`](../alerts/example.yaml). For a boxed view, see
[box-tuning.md](box-tuning.md) instead.

Do a round weekly while a view is new, and after anything changes what a camera sees (moved,
re-aimed, a new season of leaves or glare). Recordings expire on the NVR, so review within a week. Add a dated
entry for each round to the private tuning log (family-infra's `docs/logs/camera-alert-tuning.md`),
which also holds what earlier rounds learned. Never log here: entries name the household.

## 1. Read the week (free)

Home Assistant keeps every sentence it wrote in `/config/reolink_descriptions.jsonl`, and every clip
someone flagged as wrong on the card in `/config/reolink_reports.jsonl`. Copy both off the host, then:

```sh
uv run alerts/experiments/tune_described.py review descriptions.jsonl review/ --reports reports.jsonl
```

`review/report.md` shows, per camera channel, how its sentences split (described, unsure, false
alarm, plain) and what it said most. Flagged clips come last, with the notes people left. Set
`HOUSE_TZ` (e.g. `America/Chicago`) if this computer isn't in the house's timezone, or every time
is off.

Start with what stands out:

- **A high false-alarm share** (say over half) means the camera's own detection fires on things that
  aren't there: shadows, rain, headlights, plants. Describing can't fix that. Lower the camera's
  sensitivity for that kind, or give that camera kind a tighter auto-tune budget (`tuning: cameras:`).
- **Lots of plain "Person detected."** means the model wasn't asked or didn't answer: no pictures
  (no recording yet), the daily limit, or the model timing out.
- **The same vague sentence over and over** ("standing or working in the yard") means the view's
  activities don't match what actually happens there.
- **Every flagged clip.** These are the household telling you what was wrong, which is the best
  evidence you'll get.

## 2. Get the pictures (free)

`review` also made a folder per moment worth checking: every flagged clip and boxed alert, and an even
sample of each channel's week (`--sample`). A flagged recording gets a folder per sentence written during it,
since a long recording can hold several alerts and the flag only marks where the viewer paused. Fill them with the recording's keyframes around that moment:

```sh
HA_URL=https://... HA_TOKEN=... HA_SSH=user@host uv run alerts/experiments/tune_described.py fetch review/
```

It calls the integration's `reolink.save_keyframes` for each moment, then copies the pictures off
the host. `HA_TOKEN` is a long-lived token (your Home Assistant profile, Security). A moment whose
recording has expired, or never existed, gets a `no-pictures.txt` instead.

Look at the pictures yourself before asking the model anything. Often the answer is plain: nobody
was there, or the camera fired as someone left the frame.

## 3. Re-ask with today's settings (paid)

For one channel at a time, name the view that covers it:

```sh
GEMINI_API_KEY=... uv run alerts/experiments/tune_described.py ask camera_alerts.yaml backyard review/ch1
```

One model call per moment, not counted against `daily_limit`. `review/ch1/ask-backyard.md` lists the
moments least sure first: what was said then, what today's settings would say, and the answer the
model was least sure of. Work down from the top. Where the alerts stop being wrong is roughly where
the bar belongs. Each moment's `answers.json` has every answer. To try one moment again after a
change:

```sh
python3 custom_components/reolink/describer/describe.py camera_alerts.yaml backyard Person review/ch1/1203-094106/k*.jpg
```

## 4. Change what is asked

The view's `scene`, its `actions_list` (and `vehicle_actions_list`, `tally`) and the `thresholds` are the dials. Change them in the card's
Settings, Views setup tab (it checks the settings and reloads them), then re-ask the moments that were
wrong, and a few that were right, to see that you fixed one without breaking the other.

- **Describe the camera's geometry in `scene`.** The model won't know a roof filling the bottom of
  the picture is the garage it's looking down on unless you say so.
- **One yes/no per activity**, not one multiple-choice question. Two activities can both be true
  (came out of the shed, then left through the gate), and a forced choice splits them.
- **Keep one generic activity last** ("standing or working in the yard"). It is nearly always true,
  so it is said only when nothing specific is.
- **Ask about states, not motion.** "Is a car inside in the first picture? In the last?" holds up
  far better than "does a car drive in?".
- **Raise a bar rather than delete a question** when it's wrong only some of the time. A wrong
  specific alert is worse than a vague right one.
- **Anything within about 5 points of a bar is a coin flip.** Answers move a few points between runs.

The wording rules themselves (how answers become a sentence) are in `custom_components/reolink/describer/message.py`. Change them
there, add a case to `alerts/test_message.py` (free to run), and release.

## 5. Write it down

Keep a dated note of what you found and changed. It is how the next round knows which bars were
settled by evidence and which are still guesses. Keep it with your settings, not in this repo.

## Check what was silenced (free)

Alerts the AI is sure are about nothing stay off phones, so a real person silenced by mistake goes
unnoticed unless someone looks. List every one since the last round, then fetch their pictures as in step 2:

```sh
uv run alerts/experiments/tune_described.py silenced descriptions.jsonl silenced/ --since 2026-12-27
```

Tick off `silenced/silenced.md` by eye: was a person or animal there at any point? Look before the
detection too, where someone quick is most often seen. Don't ask the model, since it's what is being checked.

- **Check every one outdoors.** `--sampled VIEW` checks an even sample of 15 instead: only for an
  indoor view that fires on nothing all day.
- **One with no pictures isn't a clean one.** Say how many there were in the log.
- **A miss is a bug.** File it without household details, and import the clip with `bin/testdata`.

## Caveats

- **The pictures are a guess at the moment, not the pictures the alert saw.** The file keeps when the
  camera detected something, and the alert's pictures start then, for as long as the view's `watch`;
  `fetch` takes the recording from 12 seconds before to 12 after (`--before`, `--after`). A view with a
  longer `watch` needs more. Someone only in the pictures *before* the detection was gone before the
  alert looked: its "false alarm" is a miss, not a wrong camera.
- **The trigger is read from the sentence's words** (an animal word means Animal, a car word Vehicle,
  otherwise Person). Pass `--trigger` to `ask` when that's wrong.
- **A recording that crosses the top of the hour can come back cut short.** The NVR starts a new file
  on the hour.
- **Re-asking is not a replay.** The model's answers move a little between runs, and the settings
  may have changed since.
- **`ask` and `describe.py` send pictures to Google**, as the live alerts do.
