"""Print the alert text for what a camera saw.

  python3 describe.py [--unpushed [--anyway]] [--json] SETTINGS.yaml VIEW TRIGGER [PICTURE...]

TRIGGER is what the camera detected ("Person"). With pictures this makes ONE PAID model call
(Gemini's decisions API, GEMINI_API_KEY set) and lists the answers on stderr. With no pictures, or
if the model fails or is slow, it prints the plain wording and costs nothing.

--json prints {"text": ..., "seen": {"person"|"vehicle"|"animal": "yes"|"no"|null}} instead, so
auto-tuning (camera-card#3) can tell a false alarm. seen is all null when the model wasn't asked.
A pushed alert's also has "nothing": whether the model is sure there was nothing to alert about (camera-card#78).

--events=KEY,... also asks those of the view's own events (camera-card#44), in the same call: --json then
adds "events": {KEY: how likely the answer is yes, or null when not asked}.

--unpushed is for an event nobody is being alerted about, described only so it can be shown
later. It prints nothing unless the view's `captions` has the event and the model had something to
say. --anyway describes it whatever `captions` says: auto-tuning is paying for the call.

Paid calls are counted in SETTINGS.yaml.count and stop for the day at the settings' daily_limit.
The first call refused says so: on the end of a pushed alert, or alone with exit status 3 when
--unpushed. With `describing: false` in the settings nothing is paid for: alerts are worded plainly.
Every paid call's tokens are added up by day in SETTINGS.yaml.usage, for the card's Describing tab.
"""
import base64
import fcntl
import json
import mimetypes
import os
import sys
import urllib.request
from datetime import date

import yaml

from message import message, questions, seen, worded

DECISIONS = "https://generativelanguage.googleapis.com/v1beta/decisions"
MODEL = "gemini-decision-1"  # when the settings name none: what every cutoff was tuned on before they could
USAGE = None  # where post() adds up each day's tokens: SETTINGS.yaml.usage, set by each script
KEEP_DAYS = 31


def model(settings, own=None):
    """The model these settings name. It sits beside the cutoffs because they only fit the model they were tuned on;
    own is a view or state_checks, which can name another."""
    return (own or {}).get("model") or settings.get("model") or MODEL


def add_usage(path, day, tokens):
    """One more paid call on this day; only the last KEEP_DAYS days are kept."""
    with open(path, "a+") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        f.seek(0)
        try:
            s = json.loads(f.read())
        except ValueError:
            s = {}
        d = s.setdefault(day, {"calls": 0, "tokens": 0})
        d["calls"] += 1
        d["tokens"] += tokens
        f.seek(0)
        f.truncate()
        json.dump({k: s[k] for k in sorted(s)[-KEEP_DAYS:]}, f)


def decide_request(args):
    """questions()' --file/--yesno/--choice list as a decisions API request, as `ask-gemini decide` sent it."""
    files, qs, text, it = [], {}, [], iter(args)
    for a in it:
        if a == "--file":
            files.append(next(it))
        elif a == "--yesno":
            key, q = next(it).split("=", 1)
            qs[key] = {"type": "noul", "instructions": q.strip()}
        elif a == "--choice":
            key, rest = next(it).split("=", 1)
            q, opts = rest.rsplit(":", 1)  # the LAST colon splits the options
            qs[key] = {"type": "choice", "instructions": q.strip(),
                       "criteria": {o.strip(): "" for o in opts.split(",") if o.strip()}}
        else:
            text.append(a)
    blocks = []
    for f in files:
        with open(f, "rb") as fh:
            data = base64.b64encode(fh.read()).decode()
        blocks.append({"type": "image", "data": data, "mime_type": mimetypes.guess_type(f)[0] or "image/jpeg"})
    if " ".join(text).strip():
        blocks.append({"type": "text", "text": " ".join(text).strip()})
    return {"model": MODEL, "input": blocks, "questions": qs}


def ask(cfg, files, timeout=15):
    """The model's answers about these pictures, keyed by question. Paid."""
    return post(questions(cfg, files), timeout)


def post(args, timeout=15):
    """The decisions API's answers to questions()-style args. Paid."""
    req = urllib.request.Request(DECISIONS, json.dumps(decide_request(args)).encode(),
                                 {"Content-Type": "application/json", "x-goog-api-key": os.environ["GEMINI_API_KEY"]})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        body = json.loads(r.read())
    if USAGE:
        u = body.get("usage") or {}
        try:  # a broken count must not cost the answer
            add_usage(USAGE, date.today().isoformat(), int(u.get("total_tokens") or u.get("total_input_tokens") or 0))
        except (OSError, ValueError) as err:
            print(f"describe: usage not counted: {err!r}", file=sys.stderr)
    if body.get("error") or not body.get("answers"):
        raise RuntimeError(f"decisions API: {str(body)[:500]}")
    answers = {k: v for k, v in body["answers"].items() if isinstance(v, dict)}
    for a in answers.values():
        if isinstance(a.get("noul"), (int, float)):
            a["answer"] = "yes" if a["noul"] >= 0.5 else "no"  # confidence is for whichever side won
    return answers


def named(cfg, answers):
    """Answers as (readable question, answer, confidence), e.g. ('leaving through the gate', 'yes', 0.9)."""
    names = {f"act{i}": act for i, act in enumerate(cfg.get("actions_list", []), 1)}
    names |= {f"vact{i}": f"vehicle {act}" for i, act in enumerate(cfg.get("vehicle_actions_list", []), 1)}
    names |= {f"thing{i}": act for i, act in enumerate((cfg.get("tally") or {}).get("things", []), 1)}
    return [(names.get(k, k), v.get("answer") or v.get("choice"), v["confidence"]) for k, v in answers.items()]


def budget(path, limit, today, what="Descriptions"):
    """A check to run before each paid call: budget(...)(camera) -> (go ahead, warning to pass on)."""
    def spend(camera):
        with open(path, "a+") as f:
            fcntl.flock(f, fcntl.LOCK_EX)  # cameras are described at the same time
            f.seek(0)
            try:
                s = json.loads(f.read())
            except ValueError:
                s = {}
            if s.get("day") != today:
                s = {"day": today, "by": {}, "warned": False}
            ok, warning = sum(s["by"].values()) < limit, ""
            if ok:
                s["by"][camera] = s["by"].get(camera, 0) + 1
            elif not s["warned"]:
                top = max(s["by"], key=s["by"].get, default=camera)
                warning = (f"{what} have stopped until tomorrow: today's limit of {limit} is used up. "
                           f"{top.replace('_', ' ').capitalize()} used the most ({s['by'].get(top, 0)}).")
                s["warned"] = True
            f.seek(0)
            f.truncate()
            json.dump(s, f)
        return ok, warning
    return spend


def views(settings):
    """The views by name. COMPAT: remove `cameras:` after 2027-01-03 (their name before camera-card#38)."""
    return settings.get("views") or settings.get("cameras") or {}


def _describe(settings, camera, trigger, files, ask, spend, events=()):
    """(the text, a warning that the day's limit was just reached or '', the model's answers or None, how it went:
    described, no_pictures, limit or failed, whether the model is sure it's about nothing)."""
    cfg, t = views(settings)[camera], settings["thresholds"]
    if events:
        cfg = {**cfg, "ask_events": list(events)}
    # at most 16 pictures, evenly spaced: keyframes come every 1-2s, so a minute of footage has up to 75
    files = files[::(len(files) + 15) // 16 or 1]
    warning, how = "", "no_pictures"
    try:
        if files and spend:
            try:
                ok, warning = spend(camera)
            except OSError as err:  # a broken count must not cost the household its descriptions
                print(f"describe: not counted: {err!r}", file=sys.stderr)
                ok = True
            files, how = (files, how) if ok else ([], "limit")
        answers = ask(cfg, files) if files else None
        how = ("described" if answers else "failed") if files else how
        for name, answer, confidence in named(cfg, answers or {}):
            print(f"  {name}: {answer} {confidence:.0%}", file=sys.stderr)
        text, nothing = worded(cfg, t, answers, trigger, len(files))
        return text, warning, answers, how, nothing
    except Exception as err:  # whatever went wrong, the alert still goes out
        print(f"describe: {err!r}", file=sys.stderr)
        return message(cfg, t, None, trigger), warning, None, "failed", False


KINDS = ("person", "vehicle", "animal", "visitor", "motion")
# COMPAT: remove after 2026-12-28 (the levels `describe` took before it was a list)
OLD_LEVELS = {"push": [], "event": ["person", "vehicle", "animal", "visitor"], "motion": list(KINDS)}


def covers(describe, trigger):
    """Whether a view's `captions` (or `describe`, before camera-card#38) has this trigger."""
    kinds = OLD_LEVELS.get(describe, describe) if isinstance(describe, str) else describe or []
    if bad := [k for k in kinds if str(k).lower() not in KINDS]:
        raise ValueError(f"describe lists {', '.join(map(str, bad))}: each must be one of {', '.join(KINDS)}")
    return trigger.lower() in [str(k).lower() for k in kinds]


def describe(settings, camera, trigger, files, ask=ask, spend=None, events=()):
    """(the text of a pushed alert, what the model saw, how describing went, each event's chance of yes or None,
    whether the model is sure it's about nothing)."""
    text, warning, answers, how, nothing = _describe(settings, camera, trigger, files, ask, spend, events)
    chance = {k: ((answers or {}).get(f"ev_{k}") or {}).get("noul") for k in events}
    return " ".join(filter(None, (text, warning))), seen(answers, settings["thresholds"]), how, chance, nothing


def describe_unpushed(settings, camera, trigger, files, ask=ask, spend=None, anyway=False):
    """(text, exit status, what the model saw, how it went) for an event nobody is alerted about: text '' when there
    is nothing to keep."""
    cfg = views(settings)[camera]
    if not (covers(cfg.get("captions", cfg.get("describe")), trigger) or anyway):
        return "", 0, seen(None, settings["thresholds"]), "none"
    if not files:
        return "", 0, seen(None, settings["thresholds"]), "off" if settings.get("describing") is False else "no_pictures"
    # the fallback is worded for the push ("Someone is at the door"); here the plain wording is never shown
    quiet = {**settings, "views": {camera: {k: v for k, v in cfg.items() if k != "fallback"}}}
    text, warning, answers, how, _ = _describe(quiet, camera, trigger, files, ask, spend)
    saw = seen(answers, settings["thresholds"])
    if warning:
        return warning, 3, saw, how
    plain = message(quiet["views"][camera], settings["thresholds"], None, trigger)
    return ("" if text == plain else text), 0, saw, how


if __name__ == "__main__":
    args = sys.argv[1:]
    events = next((a.split("=", 1)[1].split(",") for a in args[:4] if a.startswith("--events=")), [])
    args = [a for a in args if not a.startswith("--events=")]
    flags = ("--unpushed", "--anyway", "--json")
    unpushed, anyway, as_json = (f in args[:3] for f in flags)
    args = [a for a in args[:3] if a not in flags] + args[3:]
    if len(args) < 3:
        sys.exit(__doc__)
    with open(args[0]) as f:
        settings = yaml.safe_load(f)
    spend = budget(args[0] + ".count", settings.get("daily_limit", 500), date.today().isoformat())
    USAGE, MODEL = args[0] + ".usage", model(settings, views(settings).get(args[1]))
    if settings.get("describing") is False:
        args = args[:3]
    if unpushed:
        text, status, saw, how = describe_unpushed(settings, args[1], args[2], args[3:], spend=spend, anyway=anyway)
        more = {}
    else:
        text, saw, how, chance, nothing = describe(settings, args[1], args[2], args[3:], spend=spend, events=events)
        status, more = 0, {"nothing": nothing} | ({"events": chance} if events else {})
    print(json.dumps({"text": text, "seen": saw, "how": how} | more) if as_json else text)
    sys.exit(status)
