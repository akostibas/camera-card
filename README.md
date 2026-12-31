# camera-card

A Home Assistant dashboard card for our Reolink cameras: recent recordings as a scrolling list,
one-tap playback, live view, and a camera grid. Start with the [product intent](docs/intent.md).

`custom_components/reolink/describer/` writes the sentence a phone alert says ("A man is leaving through the gate.") from
what a vision model sees in a camera's pictures. An admin sets up views in the
card's Settings, Views setup tab, which edits `/config/camera_alerts.yaml` (shape in `alerts/example.yaml`): each looks through one camera, says what
it alerts on and how long to watch the live picture first, and how to describe it. Each person picks
views, what reaches their phone and how loudly in the card's Settings; alerts arrive in the Home Assistant app.
Home Assistant needs `GEMINI_API_KEY` in its environment; the describer comes with the integration below. A save there is
checked first and takes effect in seconds; after editing the file by hand, reload the Reolink integration. Each alert with pictures is one paid model call, up to the settings'
`daily_limit`. `uv run alerts/test_message.py` checks the wording rules and costs nothing.
To choose what alerts on, tune it against your own week of alerts, and see what works well and what
doesn't, start at [docs/tuning.md](docs/tuning.md).

To try the wording by hand: `python3 custom_components/reolink/describer/describe.py SETTINGS.yaml VIEW TRIGGER PICTURE...`.

An event nobody is alerted about can still be described so the card can show it. The Reolink
integration below does this on its own for the detections a view lists under `captions` (see
`alerts/example.yaml`). Nothing needs adding to Home Assistant per camera.

A view with a `box` alerts only when something happens in that part of the picture ("someone opened
the mailbox"), checked by one paid yes/no call. To set one up and tune it on your own visits, see
[docs/tuning.md](docs/tuning.md).

A view can also keep standing yes/no facts about what it shows ("is our car
parked out front?", "is the garage door open?"): its `state:` block lists questions about one
picture (or about named spots cut out of it) and how each fact follows from the answers (shape in
`alerts/example.yaml`). Each fact
becomes `sensor.<fact>` (yes, no or not sure), refreshed on `state_checks`' schedule and soon after
the detections its `look_after` names (a car moving, someone at a door). Each look is one paid
call, capped by `state_checks.daily_limit` apart from the alerts. `uv run alerts/test_state.py` checks the math and costs nothing;
`python3 custom_components/reolink/describer/state.py SETTINGS.yaml CAMERA PICTURE` tries it by hand (paid). To choose
questions and spots that work on your cameras, see [docs/tuning.md](docs/tuning.md).

A camera's microphone can tell when a machine is running (a pump, a fan): one that hums at a steady pitch, and perhaps
ends in a whoosh.
`sounds:` in the settings lists what to hear (shape in `alerts/example.yaml`), and each becomes
`binary_sensor.<name>`, on while it runs, and `sensor.<name>_runs`, how many times it has. It uses the picture
feed already open, costs nothing, and keeps no sound. The numbers differ by machine and camera: the
[listen-for-a-sound](.claude/skills/listen-for-a-sound/SKILL.md) skill walks an agent (or you) through finding them.

All of these need `custom_components/reolink`: Home Assistant's own Reolink integration with our changes
on top, which plays NVR clips, keeps the recording lists fast, and serves what the card and alerts
ask for. Copy the folder into Home Assistant's `config/custom_components/` and restart; it takes the
place of the built-in integration, and deleting it brings the built-in one back. It is a copy of one
Home Assistant release (`"version"` in its `manifest.json`), so after upgrading Home Assistant run
`bin/integration-refresh <new version>` to carry our changes onto that release. Where Home Assistant
changed the same code we did, it stops and names the file to decide on. `bin/integration-refresh
--diff` shows everything that is ours.
`bin/nvr-clip` saves any stretch of the NVR's footage as an MP4, cut the way the card plays it.

```yaml
type: custom:camera-card
# optional: per NVR channel
names: {3: Gate & Shed}
entities: {0: camera.garage_fluent}
```

To link straight to a camera's live view, add `?live=<camera entity>` to the dashboard URL, e.g.
`homeassistant://navigate/dashboard-cameras/0?live=camera.backyard_fluent`. Add `&at=<epoch seconds>` for a
link about something that happened then: opened more than 5 minutes later, it plays that recording instead.

The card is two files served side by side: `card/camera-card.js` and `card/hls.min.js`, the clip
player for browsers other than Safari.

The card shows every time as the clock at the house (Home Assistant's timezone), and names that zone
beside a time whenever the phone's clock reads differently. `node card/test_time.mjs` checks it.

Use it as the only card in a panel view. `bin/dev-push` tags the committed card as a
release candidate and installs it on the Home Assistant host (which restarts, ~1 min). It reads
where to deploy from a gitignored `.dev-push.env`; run it once to see what that file needs.
`work deploy -- -m "summary"` cuts a real release from `main` and installs it, holding it for Home Assistant's
one restart a day (`.work.yaml`). It runs `bin/release`, which tags and pushes it, then pins it in
the deploy repo; `bin/release -n` shows every step without changing anything.
