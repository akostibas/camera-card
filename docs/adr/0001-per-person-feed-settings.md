# ADR 0001: Each person's feed settings live in the integration, keyed by Home Assistant user

Status: accepted, 2026-12-02 (camera-card#24)

## Context

What the card shows was decided in several places: what the NVR recorded, which detections an alert describes
(a private settings file only an agent edits), and a rule in the card that tucked away plain scheduled recordings.
The owner had to ask an agent to change any of it. Agreed direction: the cameras and Gemini are shared by the
household (sensitivity tunes itself, describing runs in the background), but what each person sees and is pushed
is theirs to set, in the card. The feed comes first; pushes follow on the same settings.

## Decision

- Settings are per Home Assistant user: a list of named camera groups, each listing its cameras and the kinds of
  clip it shows (people, cars, animals, bell, motion only, scheduled). One group with every camera is the default.
- The integration stores them (HA's storage, `reolink_prefs`) and serves only the signed-in user's own, to anyone
  signed in. The card does the hiding, from the clip's tags.
- A clip shows when any of its kinds is on for its camera's group. Hidden clips are counted on each day and one tap
  shows them; choosing a kind in the filter row overrides the settings. The old "scheduled" rule became one kind.

## Alternatives considered

- **Settings in the browser (local storage).** No server change. But they wouldn't follow a person from phone to
  laptop, and pushes, which are sent by the server, couldn't read them.
- **Settings in the household YAML file.** One place for everything. But only an agent edits it, which is the
  problem being solved, and it has no notion of who is asking.
- **Household-wide groups, per-person switches.** Less to set up for a second person. But people group cameras by
  what they care about, which differs; one shared grouping would be a compromise for both.
- **Hiding on the server.** Less sent to the card. But the card filters and counts locally today, and hidden clips
  must stay one tap away, so the card needs them anyway.

## Consequences

- Pushes per person (next step) can read the same groups; they will also need a push destination per person (#33).
- A new camera joins a person's first group, showing everything that group shows, rather than disappearing.
- Settings a person never saved behave exactly like the card did before.
