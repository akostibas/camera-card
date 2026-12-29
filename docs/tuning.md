# Tuning alerts: start here

For a person setting up the alerts they want, or an agent walking them through it. First work out
what they want to hear about and whether the cameras can tell them. Then pick the guide for that
kind of alert. What alerting is for, and what counts as better, is in
[intent-alerts.md](intent-alerts.md).

## 1. What do they want to hear about?

Ask for the moments they care about in plain words ("when a package arrives", "when the kids come
home", "if the garage is left open at night"), then sort each one:

| They want | Kind of alert | Guide |
|---|---|---|
| To know who's there and what they're doing, whenever a camera sees someone | A view, described | [described-tuning.md](described-tuning.md) |
| To hear about one thing in one place, and nothing else ("someone opened the mailbox") | A view with a `box` | [box-tuning.md](box-tuning.md) |
| To know how things stand, not what happened ("is the car out front?", "is the door open?") | A view's `state` facts | [state-tuning.md](state-tuning.md) |
| To know when a machine runs (a pump, a fan), from its hum | A `sounds` entry | [listen-for-a-sound](../.claude/skills/listen-for-a-sound/SKILL.md) |
| Fewer alerts about nothing from one camera | The camera's own sensitivity: auto-tune keeps it within a monthly false-alarm budget (`tuning:` in the settings; the card's Auto-tune tab shows how each camera stands), then [described-tuning.md](described-tuning.md) to check | |

Then check the request against the next section before promising anything.

## 2. What to expect

From tuning rounds on real cameras: outdoor yards, a gate, a street, a doorbell, a garage and a
crawl space. Your cameras will differ, so test anything that matters before relying on it.

**Works well**

- **Whether someone is there, and how many.** Head counts were right whenever someone checked them.
  "A man" or "a woman" is said only when it's clear, else "an adult".
- **Going in or out of something visible**: a gate, a shed, an outbuilding, a garage. Ask one yes/no
  per activity, and describe the scene.
- **Whether a car is in a given spot**, cut out as its own small picture: nearly never wrong, day or
  night. Light or dark holds up too, even in infrared.
- **A door or garage open or shut**, asked as a standing fact.
- **One small thing in a tight box** (a mailbox lid lifting), once the box covers just the thing.

**Works sometimes: check before relying on it**

- **What someone means to do, from one picture.** A delivery and a maintenance worker reaching for
  the doorstep look alike in a still. Expect "a person at the door" to be right more often than
  "a delivery".
- **Which way someone went, on a quick round trip.** Into the shed and back out reads as either one.
- **Cars coming and going.** Reliable when asked as "inside in the first picture? in the last?"; not
  when asked as motion. A car driving past parked cars can read as one parking.
- **Animals.** The model is often less sure than the camera's own animal detection, and tends to
  call a real but small, fast or night-time animal a false alarm. If animals matter, trust the
  camera's call and use the description as a bonus.
- **People passing through a long recording.** A few pictures spread over two minutes can fall
  either side of someone who's in view for five seconds.

**Doesn't work (today)**

- **Anything the camera's own detection never notices.** An alert starts only when the camera fires.
- **Naming a car's make or model at night.** No better than chance in infrared; use shade, and a
  second signal (the car on the WiFi) to tell your car from a stranger's.
- **Footage the NVR never recorded.** A camera that records only for people has nothing to show
  for a car with nobody in view.
- **Watching continuously**, or anything that needs video rather than a few still pictures.

**Costs and delays**

- Each described alert, boxed check and state look is one paid model call; the settings' daily
  limits cap them.
- Watching longer before describing (`watch`) catches more of what happened, and makes the alert
  arrive that much later. Someone at the door is never kept waiting.
- A false alarm the camera raises costs a call to describe, so fixing the camera's sensitivity
  saves money as well as noise.
