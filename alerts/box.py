"""Whether what a camera saw is in a view's box (camera-card#39).

  python3 box.py SETTINGS.yaml VIEW PICTURE...

ONE PAID model call (Gemini's decisions API, GEMINI_API_KEY set) is shown only the view's `box` cut out
of each picture and asked its `ask`. Prints {"yes": true, "p": 0.91}. Counted with the descriptions in
SETTINGS.yaml.count, against the settings' daily_limit: a refused call prints {"warning": ...} and exits
3, a failed one exits 1. Settings shape: alerts/example.yaml.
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


def check(settings, view, files, post=post, spend=None):
    """(JSON-ready result, exit status)."""
    cfg = views(settings)[view]
    sure = (settings.get("thresholds") or {}).get("sure", 0.5)
    if not files:
        return {"yes": False, "p": None}, 0  # nothing to look at: not in the box
    with tempfile.TemporaryDirectory() as tmp:
        cut = [str(Path(tmp, f"{i}.jpg")) for i in range(len(files))]
        for f, c in zip(files, cut):
            crop(f, cfg["box"], c)  # before any spend: a bad box costs nothing
        if spend:
            ok, warning = spend(view)
            if not ok:
                return {"warning": warning}, 3
        scene = cfg.get("scene")
        args = [x for c in cut for x in ("--file", c)] + ["--yesno", f"in_box={cfg['ask']}"]
        answer = post(args + ([f"The scene: {scene}"] if scene else []), timeout=20)["in_box"]
    p = p_yes(answer)
    return {"yes": p >= sure, "p": round(p, 3)}, 0


if __name__ == "__main__":
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    path, view, files = sys.argv[1], sys.argv[2], sys.argv[3:]
    with open(path) as f:
        settings = yaml.safe_load(f)
    if settings.get("describing") is False:  # nothing paid for: a box can't be checked, so its view alerts nobody
        print(json.dumps({"yes": False, "p": None}))
        sys.exit(0)
    describe.USAGE = path + ".usage"
    try:
        out, status = check(settings, view, files, spend=budget(path + ".count", settings.get("daily_limit", 500), date.today().isoformat()))
    except Exception as err:  # noqa: BLE001 - the caller alerts nobody
        print(f"box: {err!r}", file=sys.stderr)
        sys.exit(1)
    print(json.dumps(out))
    sys.exit(status)
