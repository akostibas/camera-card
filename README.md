# camera-card

A Home Assistant dashboard card for our Reolink cameras: recent recordings as a scrolling list,
one-tap playback, live view, and a camera grid. Start with the [product intent](docs/intent.md).

`alerts/` writes the sentence a phone alert says ("A man is leaving through the gate.") from
what a vision model sees in a camera's pictures. A household describes its cameras in
`/config/camera_alerts.yaml` (shape in `alerts/example.yaml`); each camera entry with a `push:` list
sends a described alert through Home Assistant's notify service (Pushover) whenever the camera
detects one of those things. Home Assistant needs `GEMINI_API_KEY` in its environment and
`alerts/describe.py` and `alerts/message.py` at the settings' `describer` path. Restart Home
Assistant after changing when or how a camera alerts; what is asked and how it is worded applies to
the next alert. Each alert with pictures is one paid model call, up to the settings'
`daily_limit`. `uv run alerts/test_message.py` checks the wording rules and costs nothing.

To try the wording by hand: `python3 alerts/describe.py SETTINGS.yaml CAMERA TRIGGER PICTURE...`.

An event nobody is alerted about can still be described so the card can show it. The Reolink
integration below does this on its own for any camera whose settings entry has a `channel`: it
leaves the detections listed under `push` to the alert, and describes the ones listed under
`describe` (see `alerts/example.yaml`). Nothing needs adding to Home Assistant per camera.

A camera's settings entry can also keep standing yes/no facts about what it shows ("is our car
parked out front?", "is the garage door open?"): its `state:` block lists questions about one
picture (or about named spots cut out of it) and how each fact follows from the answers (shape in
`alerts/example.yaml`). Each fact
becomes `sensor.<fact>` (yes, no or not sure), refreshed on `state_checks`' schedule and soon after
the detections its `look_after` names (a car moving, someone at a door). Each look is one paid
call, capped by `state_checks.daily_limit` apart from the alerts. `alerts/state.py` must sit next to
`describe.py`. `uv run alerts/test_state.py` checks the math and costs nothing;
`python3 alerts/state.py SETTINGS.yaml CAMERA PICTURE` tries it by hand (paid). To choose
questions and spots that work on your cameras, see [docs/state-tuning.md](docs/state-tuning.md).

Both need `custom_components/reolink`: Home Assistant's own Reolink integration with our changes
on top, which plays NVR clips, keeps the recording lists fast, and serves what the card and alerts
ask for. Copy the folder into Home Assistant's `config/custom_components/` and restart; it takes the
place of the built-in integration, and deleting it brings the built-in one back. It is a copy of one
Home Assistant release (`"version"` in its `manifest.json`), so after upgrading Home Assistant run
`bin/integration-refresh <new version>` to carry our changes onto that release. Where Home Assistant
changed the same code we did, it stops and names the file to decide on. `bin/integration-refresh
--diff` shows everything that is ours.

```yaml
type: custom:camera-card
# optional: per NVR channel
names: {3: Gate & Shed}
entities: {0: camera.garage_fluent}
```

To link straight to a camera's live view, add `?live=<camera entity>` to the dashboard URL, e.g.
`homeassistant://navigate/dashboard-cameras/0?live=camera.backyard_fluent`.

The card is two files served side by side: `card/camera-card.js` and `card/hls.min.js`, the clip
player for browsers other than Safari.

The card shows every time as the clock at the house (Home Assistant's timezone), and names that zone
beside a time whenever the phone's clock reads differently. `node card/test_time.mjs` checks it.

Use it as the only card in a panel view. `bin/dev-push` tags the committed card as a
release candidate and installs it on the Home Assistant host (which restarts, ~1 min). It reads
where to deploy from a gitignored `.dev-push.env`; run it once to see what that file needs.
`bin/release -m "summary"` cuts a real release from `main`: it tags and pushes it, then pins it in
the deploy repo. `-n` shows every step without changing anything; `--deploy` also installs it.
