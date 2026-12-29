# Setting up and tuning a boxed alert

How to turn "tell me when someone opens the mailbox" into a view with a `box` and an `ask` that
alerts when it should, using your own visits. The settings' shape is in
[`alerts/example.yaml`](../alerts/example.yaml). The example throughout is a mailbox seen by a
doorbell camera.

## 1. How a box decides

When its camera detects someone, a boxed view watches its box in the camera's last minute, which
Home Assistant holds in memory. It measures for free how much of the box changed since just before
the detection. It asks the model only if something changed, and only about the moments it did,
once the box has been still for a few seconds. A yes alerts; a no or no answer alerts nobody.

So there are two things to tune: the **box** (does a real visit change it, and a passer-by not?)
and the **ask** (does the model say yes to the moments it's shown?).

## 2. Draw a tight box

Cover the thing and an arm's reach around it, nothing else. A sidewalk, a path or a road in the box
lets passers-by through the free check, and then every one of them costs a call. Lots of empty space
in the box shrinks a hand's share of it below the gate. For the mailbox, the box went from a loose
area of the porch to just the mailbox and its lid.

Set `watch` to how long after the detection the thing you care about can still happen. A carrier
may stand a while before reaching in. Seconds where nothing changes cost nothing.

## 3. Check the free gate

Every check logs either `nothing changed in its box (at most N%)` or the model's answer. The gate
is 7% of the box. On the mailbox, hands reaching in changed 13–21% of the box. Passers-by and rain
changed 2–5%, and sun glare 9%. If real visits log under 7%, the box is too big. If passers-by
keep reaching the model, the box takes in too much of where they walk.

## 4. Collect moments

After a check, the log names the folder holding the pictures it sent (`pictures in ...`). Copy
those folders off the host. For a time already past, the `reolink.box_frames` service cuts the same
pictures from the NVR's recording. Name each folder `yes-<anything>` when the answer should have been
yes, and `no-<anything>` when not. A few of each is enough to compare wordings. Include the hard
ones: low sun, night, a passer-by brushing the box's edge.

## 5. Score wordings (paid)

`alerts/experiments/box_asks.py` asks every wording about every moment, cut the way the view cuts
them, and shows how far apart the yes and no moments came out:

```sh
python3 alerts/experiments/box_asks.py SETTINGS.yaml mailbox asks.yaml moments/
```

`asks.yaml` is `{name: wording}`. Each wording costs a fraction of a cent per moment. The model's
key is needed, so run it where the alerts run.

Ask about **what a still picture shows**, not about what someone intends. On the mailbox (the
cut-off is 0.5):

| Wording | Two real reaches | Empty |
|---|---|---|
| Is someone opening the mailbox, or putting mail into it? | 0.40, 0.40 | 0.26 |
| Is anyone touching the mailbox? | 0.45, 0.58 | 0.26 |
| Is a hand or arm touching the mailbox, its lid, or reaching into it? | 0.62, 0.65 | 0.24 |

**Show the model enough.** The model sees only the `box`, and a tight box can cut off the person doing
the thing: from the doorbell, the carrier stands behind the mailbox, hiding hand and mail. Give the view
an `ask_box` with the person's space around it; the free check keeps the tight `box`. On a week of
mailbox moments (camera-card#61), asking about the carrier on the wider picture split the one real
delivery (0.76) from every false alarm (0.27 at most), where the hand question on the box did not.

**Name what sets it apart, not what it is.** "Is a mail carrier at the mailbox?" scored residents fetching their
mail as high as the carrier. Naming the two things only the carrier has, a hat or hood and a bundle of letters for
many houses, told them apart on all 341 checks of two weeks (2026-12-29), on the camera's small stream too.

**Ask a second question for the near miss.** A carrier with nothing for the house walks past with the same hat and
bundle. An event's `ask` can be a list, all of which must be yes: the second asks whether they stand close enough to
touch the mailbox. It costs no extra call.

**Give an event its own `sure`** when its yes and no moments part somewhere other than at the household's cutoff.

"Opening" and "putting mail in" are actions over time. A single dim still of a hand at the lid
doesn't show them, so the model hedges. Naming the hand and the lid gave it something to see.
Brightening the box before asking didn't help consistently: it lifted some moments and sank others.

## 6. Put it live

Change the view's `ask` (or `box`) in the card's Views setup tab. Saving reloads the alerts.

## Timing, for the record

Brief actions like a reach last about two seconds. Live pictures from the camera take 2–4 seconds
each, so they missed it. The NVR's recording holds the moment, but it lists a recording that has
just begun only about 75 seconds later. The in-memory last minute holds the moment and has it at
once: the mailbox alert came about 13 seconds after the detection.
