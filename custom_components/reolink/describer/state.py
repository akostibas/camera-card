"""What a camera shows right now, as yes/no facts with a probability each (camera-card#6).

  python3 state.py SETTINGS.yaml CAMERA PICTURE...

ONE PAID model call (Gemini's decisions API, GEMINI_API_KEY set) asks the camera's `state.questions`
about the pictures and prints {"facts": {fact: {"p": 0.93, "says": "yes"}}, "answers": {...}}. With
`state.spots`, each spot is cut out and asked about in a call of its own, answering as "spot.question".
Paid calls are counted in SETTINGS.yaml.state-count and stop for the day at `state_checks.daily_limit`,
apart from the alerts' own count. A refused call prints {"warning": ...} once and exits 3; a failed
one exits 1. Settings shape: camera-card's alerts/example.yaml.
"""
import json
import sys
import tempfile
from datetime import date
from pathlib import Path

import yaml

import describe
from describe import budget, post

DEFAULTS = {"sure": 0.7, "daily_limit": 250}


def args(cfg, files, spot=None):
    """The camera's questions in questions()' flag form: the pictures, one yes/no each, then the scene."""
    st = cfg["state"]
    out = [x for f in files for x in ("--file", f)]
    for key, q in st["questions"].items():
        out += ["--yesno", f"{key}={q}"]
    scene = (spot or {}).get("scene") or st.get("scene") or cfg.get("scene")
    return out + ([f"The scene: {scene}"] if scene else [])


def names(cfg):
    """The answers a look gives: each question, or with spots each spot's ("left.car")."""
    qs, spots = list(cfg["state"]["questions"]), cfg["state"].get("spots") or {}
    return [f"{s}.{q}" for s in spots for q in qs] if spots else qs


def crop(src, box, dest):
    """Cut a spot out of a picture. box is [left, top, right, bottom] as fractions of its size."""
    from PIL import Image  # Home Assistant ships Pillow; only spots need it

    if not (len(box) == 4 and 0 <= box[0] < box[2] <= 1 and 0 <= box[1] < box[3] <= 1):
        raise ValueError(f"a spot's box is [left, top, right, bottom], fractions from 0 to 1, not {box!r}")
    with Image.open(src) as im:
        w, h = im.size
        im.crop((round(box[0] * w), round(box[1] * h), round(box[2] * w), round(box[3] * h))).convert("RGB").save(dest, quality=92)


def p_yes(a):
    """The probability of yes from one decisions-API answer."""
    if isinstance(a.get("noul"), (int, float)):
        return float(a["noul"])
    return a["confidence"] if a.get("answer") == "yes" else 1 - a["confidence"]


def prob(expr, p):
    """A fact's probability. A name is a question or an earlier fact ("not x" for its opposite);
    a list is all of them (multiplied); {any: [...]} is at least one of them."""
    if isinstance(expr, str):
        name = expr.removeprefix("not ").strip()
        if name not in p:
            raise ValueError(f"{name!r} is neither a question nor an earlier fact")
        return 1 - p[name] if expr.startswith("not ") else p[name]
    if isinstance(expr, list):
        out = 1.0
        for e in expr:
            out *= prob(e, p)
        return out
    if isinstance(expr, dict) and list(expr) == ["any"]:
        none = 1.0
        for e in expr["any"]:
            none *= 1 - prob(e, p)
        return 1 - none
    raise ValueError(f"a fact is a name, a list, or {{any: [...]}}, not {expr!r}")


def says(p, sure):
    return "yes" if p >= sure else "no" if p <= 1 - sure else "not sure"


def facts(cfg, answers, sure):
    """{fact: {"p", "says"}} from the model's answers, in the order the settings list them."""
    p = {k: p_yes(a) for k, a in answers.items()}
    out = {}
    for name, expr in cfg["state"]["facts"].items():
        p[name] = prob(expr, p)
        out[name] = {"p": round(p[name], 3), "says": says(p[name], sure)}
    return out


def check(settings, camera, files, post=post, spend=None):
    """(JSON-ready result, exit status)."""
    cfg, opts = (settings.get("views") or settings["cameras"])[camera], DEFAULTS | (settings.get("state_checks") or {})  # COMPAT: cameras until 2027-01-03
    facts(cfg, {k: {"noul": 0.5} for k in names(cfg)}, opts["sure"])  # bad settings cost nothing
    spots = cfg["state"].get("spots") or {}
    with tempfile.TemporaryDirectory() as tmp:
        looks = []  # (answer prefix, files, spot): a spot is its own call on its own crop
        for name, spot in spots.items():
            cut = [str(Path(tmp, f"{name}{i}.jpg")) for i in range(len(files))]
            for f, c in zip(files, cut):
                crop(f, spot["box"], c)  # before any spend: a bad box costs nothing
            looks.append((f"{name}.", cut, spot))
        answers = {}
        for prefix, pics, spot in looks or [("", files, None)]:
            if spend:
                ok, warning = spend(camera)
                if not ok:
                    return {"warning": warning}, 3
            answers |= {prefix + k: a for k, a in post(args(cfg, pics, spot), timeout=30).items()}
    return {"facts": facts(cfg, answers, opts["sure"]),
            "answers": {k: round(p_yes(a), 3) for k, a in answers.items()}}, 0


if __name__ == "__main__":
    if len(sys.argv) < 4:
        sys.exit(__doc__)
    path, camera, files = sys.argv[1], sys.argv[2], sys.argv[3:]
    with open(path) as f:
        settings = yaml.safe_load(f)
    describe.USAGE, describe.MODEL = path + ".usage", describe.model(settings, settings.get("state_checks"))
    limit = (DEFAULTS | (settings.get("state_checks") or {}))["daily_limit"]
    try:
        out, status = check(settings, camera, files, spend=budget(path + ".state-count", limit, date.today().isoformat(), "Camera state checks"))
    except Exception as err:  # noqa: BLE001 - the caller keeps the last answer
        print(f"state: {err!r}", file=sys.stderr)
        sys.exit(1)
    print(json.dumps(out))
    sys.exit(status)
