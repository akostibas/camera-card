# ADR 0002: Where the cars are is decided here, and tested by replaying each household's own history

Status: accepted, 2026-12-06 (camera-card#49, part of #15)

## Context

The cameras answer yes/no questions about parking spots. Turning those answers, plus phone trips, into "where
is each car" took a growing set of rules: the newest evidence wins, a trip outlasts the camera, a car can't be in
two spots, and so on. They were written as Home Assistant templates in the household's own config. The only way
to try one was to deploy it and wait for the situation to happen again. Each fix was checked against the bug in
front of it, never against the earlier ones.

That cost us twice in one day. A visitor's light car in a street spot took the light car out of the garage. The
fix for that, "a car can't be in two spots", was deployed and verified, and it held the dark car in the wrong spot
for three hours on the evening before. Nobody would have seen it until it happened again. A first replay of that
evening found it in seconds.

## Decision

- The rules live in this repo as plain Python (`custom_components/reolink/whereabouts.py`), with no Home
  Assistant needed, so the same code can serve Home Assistant (#50) and a replay.
- `bin/replay` exports a stretch of Home Assistant's recorded history as a case: the camera answers, trips, who
  was home, the sun, and what Home Assistant showed. It replays the case through the rules, compares the result
  with what Home Assistant showed, and checks `expect.yaml`, the household's note of what really happened.
- Cases are household data. They live in `testdata/cases/`, which is gitignored, and are never committed. The
  repo's own tests use made-up timelines, one per rule.
- A wrong reading becomes a new case. Rules and settings change until every case holds.

## Alternatives considered

- **Keep the templates and run a throwaway Home Assistant in tests.** Least rewriting, and the code under test
  is the code that runs. But it's slow and fragile to drive, and the rules stay in a language that's hard to read
  and reason about, which is how they got tangled.
- **Commit cases to a private repo.** Version history and a second copy. But the pictures and timelines belong
  together, pictures don't belong in git, and the labels are written once. The working copy is covered by the
  household's backups.
- **Write the rules down as a numbered list.** Cheap and readable. But it can't check anything: the list and the
  code drift apart, and nothing catches a fix that breaks an earlier case.

## Consequences

- Until #50, the household's templates and this module are two copies of the same rules. A rule change goes into
  both, and `--compare` on a fresh case shows whether they agree.
- A clone with no cases of its own only has the made-up tests. Tuning for a street needs that street's history.
- Export reads the recorder database over ssh and assumes Home Assistant's schema. A schema change breaks export,
  not the rules or the replay.
