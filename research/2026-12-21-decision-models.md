# Which model should answer the cameras' questions? (camera-card#72)

2026-12-21. Gemini Decision 1 (in use), Gemini Decision 2 (out 2026-12-15) and Jev 1.16 (out 2026-12-16), asked the live settings' own questions about the same labelled pictures: 19 recordings (15 street, 4 side yard; 3 runs each), 14 stretches of empty street, and 164 stills of the garage and two curb spots. Scored at today's cutoffs, all of which were tuned on Decision 1. Script: alerts/experiments/compare_models.py. Raw answers: testdata/state/models-2026-12-21 (not committed).

Jev takes pictures only behind an opt-in header its maker calls not production-ready, and bills by picture size, so it was tried with pictures 896 and 1568 pixels wide, on its US-only endpoint (10% more).

## Describing a clip

| 45 street answers each | Decision 1 | Decision 2 | Jev, 896 | Jev, 1568 |
|---|---|---|---|---|
| Activities missed | 0 | 0 | 6 | 5 |
| Activities invented | 3 | 0 | 1 | 3 |
| Headcount right | 36 | 45 | 38 | 39 |
| Lowest real thing / highest imagined | 0.93 / 0.84 | 0.96 / 0.76 | 0.85 / 0.85 | 0.92 / 0.58 |
| Cost of one clip | $0.0019 | $0.0018 | $0.0012 | $0.0034 |

- Decision 2 made no mistakes, at cutoffs tuned for its predecessor, on recordings mostly the same as those they were tuned on. It alone saw both people walking at dusk, and it alone reported a car pulling away that the labels confirm (it said van; it was an SUV).
- Decision 1 and Jev called a brisk walker a jogger. Jev missed a shopping trolley (0.85 to 0.92, under the 0.9 bar in 5 of 6 answers).
- Every model called all 14 empty stretches a false alarm. Every model also missed the one real person in the side yard: the pictures start after they've gone (#67).

## Where the cars are

| Right / wrong / not sure at 0.6 | Decision 1 | Decision 2 | Jev, 896 | Jev, 1568 |
|---|---|---|---|---|
| Garage: a car? | 98 / 0 / 0 | 98 / 0 / 0 | 95 / 2 / 1 | 97 / 1 / 0 |
| Left curb: a car? | 65 / 0 / 1 | 52 / 7 / 7 | 55 / 2 / 9 | 49 / 2 / 15 |
| Left curb: the light one? | 55 / 1 / 4 | 46 / 10 / 4 | 34 / 12 / 14 | 34 / 9 / 17 |
| Right curb: a car? | 57 / 3 / 6 | 59 / 4 / 3 | 59 / 3 / 4 | 59 / 3 / 4 |

- Decision 2 said no to a car in plain daylight, half hidden by a tree. "Is a car **standing** at the near curb, **even if a tree or bush hides part of it**?" plus a scene that mentions the tree got 66 of 66 right (real 0.82 and up, empty 0.04 and down).
- "Is it the light one?" at night did not improve on Decision 2 or Jev with any of four wordings: 7 to 10 wrong of the first 30, against 0 or 1 on Decision 1. A light car read as dark is reported as the other car.
- The right curb spot at night, behind a tree, is beyond all three.

## Time and money

The cameras use about 1.6 million tokens a day: $4.90 a month on either Gemini, roughly $3 on Jev at 896 pixels (half that until 2027), more than Gemini at 1568. Jev answered a clip in 0.4 s against 2.5 s, but its pictures were shrunk before sending and Gemini's weren't, so part of that is upload time.

## Real alerts

The recordings above cover only the street and the side yard, so both Gemini models were also asked about 66 alerts from the last nine days: garage, backyard, side yard, crawl space and attic. Three Sonnet agents judged each sentence against its pictures, without knowing which model wrote it.

| 66 alerts | Decision 1 | Decision 2 |
|---|---|---|
| Right | 45 | 51 |
| Partly right | 11 | 9 |
| Vague ("Person detected.") | 1 | 2 |
| Wrong | 9 | 4 |

- They said the same thing 33 times, right every time. Of the other 33, Decision 2 was better on 18, Decision 1 on 11, and 4 were ties.
- The side yard at night gained most: five empty scenes Decision 1 called an animal or a bare "Person detected." were false alarms to Decision 2.
- Decision 2's own mistakes: a dark thing that never moves read as "maybe a cat", a cat read as a dog, and three adults "walking out" of the garage when nobody did. The judges' fourth, a man in the crawl space they saw as empty, has what looks like a head at the picture's edge.
- Ten doorbell rings, one picture each: the same sentence for 8, and no clear mistake in the other 2.
- **The mailbox stays on Decision 1 for now.** Over 22 moments, with the wording worked out on Decision 1, Decision 2 never gave "is a mail carrier at the mailbox?" more than 0.15, including two pictures with a carrier in plain view. Decision 1 isn't good at it either: rebuilt from the recording, only 2 of 11 alerts reached the 0.5 bar again, so these pictures aren't quite those the live check saw.

## So

Decision 2 describes alerts, at the cutoffs in use. Car positions and the mailbox stay on Decision 1. The settings name the model, for the household and for any view or the car checks, so each can move when it's ready. Whether the two left behind are a matter of wording or of the model isn't known: camera-card#73.

## Not tested

Cars coming and going from the garage, animals other than cats and dogs, and any other mailbox wording on Decision 2.
