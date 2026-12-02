"""What a camera shows right now, as yes/no facts with a probability each (camera-card#6).

  python3 state.py SETTINGS.yaml CAMERA PICTURE...

ONE PAID model call (Gemini's decisions API, GEMINI_API_KEY set) asks the camera's `state.questions`
about the pictures and prints {"facts": {fact: {"p": 0.93, "says": "yes"}}, "answers": {...}}.
Paid calls are counted in SETTINGS.yaml.state-count and stop for the day at `state_checks.daily_limit`,
apart from the alerts' own count. A refused call prints {"warning": ...} once and exits 3; a failed
one exits 1. Settings shape: alerts/example.yaml.
"""
import json
import sys
from datetime import date

import yaml

from describe import budget, post

DEFAULTS = {"sure": 0.7, "daily_limit": 250}


def args(cfg, files):
    """The camera's questions in questions()' flag form: the pictures, one yes/no each, then the scene."""
    st = cfg["state"]
    out = [x for f in files for x in ("--file", f)]
    for key, q in st["questions"].items():
        out += ["--yesno", f"{key}={q}"]
    scene = st.get("scene") or cfg.get("scene")
    return out + ([f"The scene: {scene}"] if scene else [])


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
    cfg, opts = settings["cameras"][camera], DEFAULTS | (settings.get("state_checks") or {})
    facts(cfg, {k: {"noul": 0.5} for k in cfg["state"]["questions"]}, opts["sure"])  # bad settings cost nothing
    if spend:
        ok, warning = spend(camera)
        if not ok:
            return {"warning": warning}, 3
    answers = post(args(cfg, files), timeout=30)
    return {"facts": facts(cfg, answers, opts["sure"]),
            "answers": {k: round(p_yes(a), 3) for k, a in answers.items()}}, 0


if __name__ == "__main__":
    if len(sys.argv) < 4:
        sys.exit(__doc__)
    path, camera, files = sys.argv[1], sys.argv[2], sys.argv[3:]
    with open(path) as f:
        settings = yaml.safe_load(f)
    limit = (DEFAULTS | (settings.get("state_checks") or {}))["daily_limit"]
    try:
        out, status = check(settings, camera, files, spend=budget(path + ".state-count", limit, date.today().isoformat(), "Camera state checks"))
    except Exception as err:  # noqa: BLE001 - the caller keeps the last answer
        print(f"state: {err!r}", file=sys.stderr)
        sys.exit(1)
    print(json.dumps(out))
    sys.exit(status)
