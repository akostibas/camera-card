# /// script
# requires-python = ">=3.13"
# dependencies = ["pyyaml"]
# ///
"""Review a week of described alerts against the pictures they were about. Guide: docs/described-tuning.md.

  tune_described.py review DESCRIPTIONS.jsonl OUTDIR [--reports REPORTS.jsonl] [--days 7] [--sample 15]
  tune_described.py silenced DESCRIPTIONS.jsonl OUTDIR --since 2026-12-27 [--sampled VIEW ...] [--sample 15]
  tune_described.py fetch OUTDIR [--before 12] [--after 12]
  tune_described.py ask SETTINGS.yaml VIEW OUTDIR/ch5 [--trigger Person]

review (free) reads Home Assistant's /config/reolink_descriptions.jsonl (and reolink_reports.jsonl, the
clips flagged on the card) and writes OUTDIR/report.md: per channel, how often it said what, every
flagged clip, and a folder per moment to check (all flagged ones and boxed alerts, an even sample of the rest).
silenced (free) does the same for the alerts kept off phones because the AI was sure nothing was there: a
folder for every one since a date, or an even sample for the views named with --sampled.
fetch (free) fills each folder with the recording's keyframes around that moment, through the
integration's reolink.save_keyframes: needs HA_URL and HA_TOKEN (a long-lived token) and HA_SSH (to copy
the pictures off the host). ask (PAID: one model call per moment, GEMINI_API_KEY set, not counted against
daily_limit) re-asks today's settings about one channel's moments and lists them least sure first, with
what was said then and what would be said now.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "custom_components/reolink/describer"))
import describe  # noqa: E402
from describe import _describe, ask as model_ask, named, views  # noqa: E402

HOST_CACHE = os.environ.get("HA_CACHE_DIR", "/opt/homeassistant/cache")  # the container's /cache, on the host
AT_ONCE = 3  # moments fetched side by side
# Times are shown in the house's zone, which this computer may not share (HOUSE_TZ, e.g. America/Chicago).
TZ = ZoneInfo(os.environ["HOUSE_TZ"]) if os.environ.get("HOUSE_TZ") else None
# Which trigger a sentence came from, read from its words when the record has no "why" (before 2026-12-04).
TRIGGERS = [("Animal", r"\b(animal|cat|dog|rat|mouse|raccoon|squirrel|bird|deer|possum|skunk)s?\b"),
            ("Vehicle", r"\b(car|vehicle|truck|van)s?\b"), ("Person", r".")]


def kind(text):
    lower = text.lower()
    if "false alarm" in lower:
        return "false alarm"
    if lower.startswith(("maybe", "possibly")) or " may be " in lower or " maybe " in lower:
        return "unsure"
    if re.match(r"^(person|vehicle|animal|motion|visitor) detected\.?$", lower):
        return "plain"
    return "described"


def read(path):
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def evenly(rows, n):
    return rows if len(rows) <= n else [rows[i * len(rows) // n] for i in range(n)]


def review(args):
    everything = read(args.descriptions)
    newest = max(r["t"] for r in everything)
    since = newest - args.days * 86400
    week = [r for r in everything if r["t"] >= since]
    # Since 2026-12-04 most records are a detection that wrote no sentence, only why ("why", no "text").
    silent = [r for r in week if not r["text"]]
    everything = [r for r in everything if r["text"]]
    rows = sorted((r for r in week if r["text"]), key=lambda r: r["t"])
    flags = []
    if args.reports and args.reports.exists():
        sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "custom_components/reolink"))
        from reports import merged  # noqa: E402
        for f in merged(args.reports.read_text().splitlines()):
            # A flag names its recording's start and how far into it the card was ("at", seconds).
            f["t"] = datetime.fromisoformat(f["start"]).timestamp() + float(f.get("at") or 0)
            if f["t"] >= since:
                flags.append(f)
    out = args.outdir
    out.mkdir(parents=True, exist_ok=True)
    lines = [f"# Described alerts, {args.days} days to {datetime.fromtimestamp(newest, TZ):%Y-%m-%d %H:%M}", ""]
    for ch in sorted({r["ch"] for r in rows}):
        mine = [r for r in rows if r["ch"] == ch]
        counts = Counter(kind(r["text"]) for r in mine)
        seen_by = sorted({(r.get("why") or {}).get("view") for r in mine} - {None})
        lines += [f"## Channel {ch} ({', '.join(seen_by) or 'no view named'}): {len(mine)} sentences", "",
                  ", ".join(f"{k} {n} ({n / len(mine):.0%})" for k, n in counts.most_common()), "",
                  "Most said:", ""] + [f"- {n}× {t}" for t, n in Counter(r["text"] for r in mine).most_common(8)] + [""]
        quiet = Counter(why(r) for r in silent if r["ch"] == ch)
        if quiet:
            lines += [f"Also {sum(quiet.values())} detections that wrote nothing:", ""] + \
                     [f"- {n}× {w}" for w, n in quiet.most_common(8)] + [""]
        for r in evenly(mine, args.sample):
            moment(out, r, None)
    # A boxed view's alerts are records with an "event" and no sentence; every one is worth a look.
    boxed = [r for r in silent if r.get("event")]
    if boxed:
        lines += ["## Boxed views' alerts (check each by eye: docs/box-tuning.md)", ""]
        for ev, n in Counter(r["event"] for r in boxed).most_common():
            when = ", ".join(f"{datetime.fromtimestamp(r['t'], TZ):%a %m-%d %H:%M}" for r in boxed if r["event"] == ev)
            lines += [f"- {n}× {ev}: {when}"]
        for r in boxed:
            moment(out, r, None)
        lines.append("")
    if flags:
        lines += ["## Flagged on the card", "", "| When | Camera | Said | Shown | Notes |", "|---|---|---|---|---|"]
        for f in sorted(flags, key=lambda f: f["t"]):
            said = " / ".join(f.get("said") or []) or "(nothing)"
            lines.append(f"| {datetime.fromtimestamp(f['t'], TZ):%m-%d %H:%M} | {f.get('camera', f['ch'])} | {said} "
                         f"| {f.get('shown', '')} | {'; '.join(f['notes']) or '(no note)'} |")
            notes = f["notes"] or ["(flagged, no note)"]
            # A recording can run minutes and the flag sits wherever the viewer paused, so look where each
            # sentence was written instead; only a clip with none is looked at around the flag.
            lo = datetime.fromisoformat(f["start"]).timestamp() - 5
            hi = datetime.fromisoformat(f["end"]).timestamp() + 5 if f.get("end") else f["t"] + 60
            written = [r for r in everything if r["ch"] == f["ch"] and lo <= r["t"] <= hi]
            for r in written:
                moment(out, r, notes)
            if not written:
                moment(out, {"ch": f["ch"], "t": f["t"], "text": said, "before": 10, "after": 15}, notes)
        lines.append("")
    (out / "report.md").write_text("\n".join(lines))
    print(out / "report.md")


def silenced(args):
    since = datetime.fromisoformat(args.since).replace(tzinfo=TZ).timestamp()
    views_ = {}
    for r in sorted(read(args.descriptions), key=lambda r: r["t"]):
        if r["t"] >= since and (r.get("why") or {}).get("alert") == "nothing":
            views_.setdefault(r["why"]["view"], []).append(r)
    if unknown := set(args.sampled) - set(views_):
        print(f"silenced: nothing from {', '.join(sorted(unknown))} since {args.since}", file=sys.stderr)
    args.outdir.mkdir(parents=True, exist_ok=True)
    lines = [f"# Alerts silenced since {args.since}: was anyone, or any animal, really there?", ""]
    for view, mine in sorted(views_.items()):
        picks = evenly(mine, args.sample) if view in args.sampled else mine
        lines += [f"## {view} (channel {mine[0]['ch']}): {len(mine)} silenced, {len(picks)} to check", ""]
        for r in picks:
            d = moment(args.outdir, r, None)
            lines.append(f"- [ ] {datetime.fromtimestamp(r['t'], TZ):%a %m-%d %H:%M:%S} {r['why']['kind']}: {d.relative_to(args.outdir)}")
        lines.append("")
    if not views_:
        lines.append("None.")
    (args.outdir / "silenced.md").write_text("\n".join(lines) + "\n")
    print(args.outdir / "silenced.md")


def why(r):
    w = r.get("why") or {}
    if "box" in w:
        return f"{w.get('view')} box (see box-tuning)"
    return f"{w.get('view')} {w.get('kind')}: alert {w.get('alert')}, look {w.get('look')}" if w else r.get("event", "?")


def moment(out, r, notes):
    prefix = "box-" if r.get("event") else "flagged-" if notes is not None else ""
    d = out / f"ch{r['ch']}" / (prefix + f"{datetime.fromtimestamp(r['t'], TZ):%m%d-%H%M%S}")
    d.mkdir(parents=True, exist_ok=True)
    kind_ = (r.get("why") or {}).get("kind")
    trigger = kind_.capitalize() if kind_ in ("person", "vehicle", "animal") else \
        next((name for name, pattern in TRIGGERS if re.search(pattern, r["text"].lower())), "Person")
    (d / "said.json").write_text(json.dumps({**r, "trigger": trigger, "notes": notes or []}, indent=1))
    return d


def fetch(args):
    url, token, ssh = (os.environ.get(k) for k in ("HA_URL", "HA_TOKEN", "HA_SSH"))
    if not (url and token and ssh):
        sys.exit("fetch: set HA_URL, HA_TOKEN (a long-lived token from your Home Assistant profile) and HA_SSH")

    def one(said):
        d, r = said.parent, json.loads(said.read_text())
        if any(d.glob("k*.jpg")):
            return
        # A flag marks where the viewer was in the recording, so it looks either side of it.
        t = datetime.fromtimestamp(r["t"]).astimezone()
        before, after = r.get("before", args.before), r.get("after", args.after)
        body = {"channel": r["ch"], "width": 1280, "start": (t - timedelta(seconds=before)).isoformat(),
                "end": (t + timedelta(seconds=after)).isoformat()}
        req = urllib.request.Request(f"{url}/api/services/reolink/save_keyframes?return_response",
                                     json.dumps(body).encode(), {"Authorization": f"Bearer {token}",
                                                                 "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:
                files = json.load(resp)["service_response"]["files"]
        except Exception as err:  # an expired recording is common: note it and carry on
            (d / "no-pictures.txt").write_text(f"{err}\n")
            print(f"{d.name}: no pictures ({err})", file=sys.stderr)
            return
        host = [f.replace("/cache", HOST_CACHE, 1) for f in files]
        subprocess.run(["scp", "-q", *(f"{ssh}:{f}" for f in host), str(d)], check=True)
        for i, f in enumerate(sorted(d.glob("*.jpg"))):
            f.rename(d / f"k{i:02d}.jpg")
        print(f"{d.parent.name}/{d.name}: {len(files)} pictures", file=sys.stderr)

    # Few at a time: downloads take turns on the host's one NVR connection, which live alerts use too.
    with ThreadPoolExecutor(AT_ONCE) as pool:
        list(pool.map(one, sorted(args.outdir.glob("ch*/*/said.json"))))


def ask(args):
    settings = yaml.safe_load(args.settings.read_text())
    if args.view not in views(settings):
        sys.exit(f"ask: no view {args.view} in {args.settings} (it has {', '.join(views(settings))})")
    cfg = views(settings)[args.view]
    describe.MODEL = describe.model(settings, cfg)
    if not os.environ.get("GEMINI_API_KEY"):
        sys.exit("ask: set GEMINI_API_KEY")
    rows, failed = [], 0
    for said in sorted(args.chdir.glob("*/said.json")):
        d, r = said.parent, json.loads(said.read_text())
        files = sorted(str(f) for f in d.glob("k*.jpg"))
        if not files or r.get("event"):  # a box's alert has its own question: docs/box-tuning.md
            continue
        text, _, answers, *_ = _describe(settings, args.view, args.trigger or r["trigger"], files, model_ask, None)
        # Live alerts fall back to plain wording when the model fails; a review must not pass that off as an answer.
        if answers is None:
            failed += 1
            print(f"{d.name}: the model gave no answer (see above)", file=sys.stderr)
            if failed == 3 and not rows:
                sys.exit("ask: the model failed 3 times in a row: check GEMINI_API_KEY and the network")
            continue
        (d / "answers.json").write_text(json.dumps(answers, indent=1))
        # follow-up questions are noise when their premise is false (what kind of animal, with no animal)
        a = answers or {}
        moot = {"kind": a.get("animal", {}).get("answer") != "yes", "shade": a.get("move", {}).get("choice") == "no car there",
                "count": a.get("person", {}).get("answer") != "yes", "ages": a.get("person", {}).get("answer") != "yes"}
        least = min((n for n in named(cfg, a) if not moot.get(n[0])), key=lambda n: n[2], default=("", "", 2))
        rows.append((least[2], d.name, r["text"], text, f"{least[0]}: {least[1]} {least[2]:.0%}" if least[0] else "", r["notes"]))
        print(f"{d.name}: {text}", file=sys.stderr)
    lines = [f"# {args.view}, re-asked with today's settings, least sure first", "",
             "| Moment | Said then | Would say now | Least sure answer | Flag notes |", "|---|---|---|---|---|"]
    lines += [f"| {m} | {then} | {now} | {why} | {'; '.join(notes)} |" for _, m, then, now, why, notes in sorted(rows)]
    (args.chdir / f"ask-{args.view}.md").write_text("\n".join(lines) + "\n")
    print(args.chdir / f"ask-{args.view}.md")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("review")
    r.add_argument("descriptions", type=Path)
    r.add_argument("outdir", type=Path)
    r.add_argument("--reports", type=Path)
    r.add_argument("--days", type=int, default=7)
    r.add_argument("--sample", type=int, default=15, help="moments to check per channel, besides flagged ones")
    s = sub.add_parser("silenced")
    s.add_argument("descriptions", type=Path)
    s.add_argument("outdir", type=Path)
    s.add_argument("--since", required=True, metavar="YYYY-MM-DD", help="the day of the last round, so none is skipped")
    s.add_argument("--sampled", nargs="*", default=[], metavar="VIEW", help="views that fire on nothing too often to check every one")
    s.add_argument("--sample", type=int, default=15, help="how many to check from each of those")
    f = sub.add_parser("fetch")
    f.add_argument("outdir", type=Path)
    f.add_argument("--before", type=int, default=12, help="seconds of recording before the detection")
    f.add_argument("--after", type=int, default=12, help="and after it, which is when the alert looks (the view's watch)")
    a = sub.add_parser("ask")
    a.add_argument("settings", type=Path)
    a.add_argument("view")
    a.add_argument("chdir", type=Path, help="one channel's folder from review, e.g. OUTDIR/ch5")
    a.add_argument("--trigger", help="override the trigger read from each sentence")
    args = p.parse_args()
    {"review": review, "silenced": silenced, "fetch": fetch, "ask": ask}[args.cmd](args)


if __name__ == "__main__":
    main()
