"""Which of a view's box events happened (camera-card#39, #47).

  python3 box.py SETTINGS.yaml VIEW PICTURE...

ONE PAID model call (Gemini's decisions API, GEMINI_API_KEY set) is shown only the view's `ask_box` (else
its `box`) cut out of each picture and asked each of its events' `ask`, together. Prints {"yes": {"opened": true},
"p": {"opened": 0.91}}; events without an ask aren't the model's to answer. Counted with the descriptions in
SETTINGS.yaml.count, against the settings' daily_limit: a refused call prints {"warning": ...} and exits
3, a failed one exits 1. Settings shape: camera-card's alerts/example.yaml.
"""
import json
import sys
import tempfile
from datetime import date
from pathlib import Path

import yaml

import describe
from describe import budget, post, views
from state import crop, p_yes


def asked(cfg):
    """{event: its question}, for the events the model answers. COMPAT: a lone `ask` is event "yes" until 2027-01-04."""
    if "events" not in cfg:
        return {"yes": str(cfg["ask"]).strip()} if cfg.get("ask") else {}
    return {k: str(ev["ask"]).strip() for k, ev in (cfg["events"] or {}).items() if (ev or {}).get("ask")}


def check(settings, view, files, post=post, spend=None):
    """(JSON-ready result, exit status)."""
    cfg = views(settings)[view]
    sure = (settings.get("thresholds") or {}).get("sure", 0.5)
    qs = asked(cfg)
    if not files or not qs:
        return {"yes": dict.fromkeys(qs, False), "p": dict.fromkeys(qs)}, 0  # nothing to look at, or to ask
    with tempfile.TemporaryDirectory() as tmp:
        cut = [str(Path(tmp, f"{i}.jpg")) for i in range(len(files))]
        for f, c in zip(files, cut):
            crop(f, cfg.get("ask_box") or cfg["box"], c)  # before any spend: a bad box costs nothing
        if spend:
            ok, warning = spend(view)
            if not ok:
                return {"warning": warning}, 3
        scene = cfg.get("scene")
        args = [x for c in cut for x in ("--file", c)] + [x for k, q in qs.items() for x in ("--yesno", f"{k}={q}")]
        answers = post(args + ([f"The scene: {scene}"] if scene else []), timeout=20)
    p = {k: round(p_yes(answers[k]), 3) for k in qs}
    return {"yes": {k: v >= sure for k, v in p.items()}, "p": p}, 0


if __name__ == "__main__":
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    path, view, files = sys.argv[1], sys.argv[2], sys.argv[3:]
    with open(path) as f:
        settings = yaml.safe_load(f)
    if settings.get("describing") is False:  # nothing paid for: a box can't be checked, so its view alerts nobody
        print(json.dumps({"yes": {}, "p": {}}))
        sys.exit(0)
    describe.USAGE, describe.MODEL = path + ".usage", describe.model(settings, views(settings).get(view))
    try:
        out, status = check(settings, view, files, spend=budget(path + ".count", settings.get("daily_limit", 500), date.today().isoformat()))
    except Exception as err:  # noqa: BLE001 - the caller alerts nobody
        print(f"box: {err!r}", file=sys.stderr)
        sys.exit(1)
    print(json.dumps(out))
    sys.exit(status)
