# Setting up and tuning camera state

How to turn "is our car out front?" into a camera `state` block that gives the right answer, using
your own pictures. The settings' shape is in [`alerts/example.yaml`](../alerts/example.yaml).

## 1. Collect stills

Save one still per hour from each camera for a few days, covering day, night, sun glare and every
situation you care about (each car in each spot, spots empty, a stranger's car). Name them
`<camera>_<YYYY-MM-DDTHH>.jpg` in one folder. Use full-size pictures: in the sub stream, a car at
the curb is only a few pixels wide.

Label them in a `labels.yaml`, by hour ranges you checked by eye:

```yaml
doorbell:
  - [2026-11-28T15, 2026-11-29T17, {left.car: true, left.light: true, right.car: false}]
```

Leave out hours you can't tell yourself, and hours with something passing through a spot.

## 2. Cut the view into spots

If what you ask about is small in the picture (a car across a yard, at night), give each place its
own `spots` box. The model then sees only that spot. In testing, asking about the whole frame missed a
dark car half behind a tree. On crops, "is a car parked here?" was never wrong in 148
of them. A box is `[left, top, right, bottom]` as fractions of the picture. Keep it tight: cut off
the far curb and streetlights so they can't be mistaken for your spot.

## 3. Ask about what a crop shows

- **Is something there**, then **what it looks like**: "is a car parked here?", "is it light-coloured?".
  Ask these as separate questions and combine them in `facts`.
- **Don't name car models at night.** In infrared, asking for a make and model by name was no
  better than chance. Shade (light or dark) held up far better.
- **Tell cars apart by what you know, not by the picture alone.** With two cars of different shades,
  "a car here that isn't light" is the dark one. It will also fire for a stranger's dark car, so
  pair it with another signal (the car on your WiFi) where that matters.
- Add `night` and `sun` questions while tuning, so the score splits by light. Drop them once you're done.

## 4. Score wordings on your stills (paid)

`alerts/experiments/state_questions.py` asks every question about every still, cutting spots the
way Home Assistant will, then scores the answers against your labels:

```sh
uv run --with pyyaml --with pillow alerts/experiments/state_questions.py variants.yaml stills/ out.jsonl
uv run --with pyyaml --with pillow alerts/experiments/state_questions.py --score out.jsonl labels.yaml variants.yaml --sure 0.6
```

`variants.yaml` is `{camera: its state block}`. Put several wordings of a question side by side under
different names and keep the best. `--sure` is your `state_checks.sure`. A run costs about a
hundredth of a cent per still per spot.

Read the table for **wrong** first: a confident wrong answer is worse than "not sure". Then look at
"not sure" by light. A question that is unsure every night is unsure because the picture is, and
rewording rarely fixes that.

## 5. Put it live

Copy the winning `spots`, `questions` and `facts` into the camera's `state` block and restart Home
Assistant. Each spot is one call per look, so a camera with two spots costs twice as much. Count
that against `state_checks.daily_limit`.

## 6. Replay where the cars were

The camera answers above feed rules that decide where each car is: which spot, driving, parked away.
Those rules can't be judged one picture at a time, so `bin/replay` runs a stretch of recorded history
through them. Free: no model is asked.

```sh
bin/replay export visitor 2026-11-20T16:00 2026-11-21T09:00 where.yaml   # from Home Assistant's history
bin/replay run visitor --compare   # where the rules put each car, and where Home Assistant showed it
```

`where.yaml` is a `whereabouts` block: the places (each with the facts that name a car there) and the
cars (each with its phone-trip switch). Export reads the recorder database on the host in
`.dev-push.env`, read-only.

A case is a folder in `testdata/cases/`. That folder is never committed: a timeline is a record of when
the household comes and goes. In a worktree, `bin/replay` uses the main checkout's `testdata/`. Write
what really happened into the case's `expect.yaml` (`- {from: 2026-11-20T19:30, to: 2026-11-20T22:45,
blue: Street right}`) and a sentence in `note.md`. Every run then checks it.

When a car reads wrong, export the stretch around it as a new case, write down what really happened,
and change the rules or settings until every case holds. `--compare` shows where the result now differs
from what Home Assistant showed, which should be only the moments you meant to change.
`custom_components/test_whereabouts.py` shows each rule on a made-up timeline.
