"""Camera state wording experiments (camera-card#6). PAID: one decide call per still.

  python3 state_questions.py VARIANTS.yaml STILLS_DIR OUT.jsonl [--model M]     ask every question about each still
  python3 state_questions.py --score OUT.jsonl LABELS.yaml [VARIANTS.yaml] [--sure 0.7]   how each did, by light

VARIANTS.yaml: {camera prefix: a camera's `state` block}: scene, questions, and optionally spots
(each cut out and asked on its own, answers "spot.key") and facts. Stills are named
<camera>_<YYYY-MM-DDTHH>.jpg. LABELS.yaml: {camera: [[from hour, to hour, {key: true|false}], ...]},
hours inclusive; a still in no range is left out. A key is a question, "spot.question", or, given
VARIANTS.yaml, a fact. Light comes from questions named `night` (infrared) and `sun` (sun or glare
in view), as the model answered them.
"""
import json
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "custom_components/reolink/describer"))
import describe  # noqa: E402
from describe import post  # noqa: E402
from state import args, crop, facts, p_yes  # noqa: E402


def run(variants, stills, out):
    done = {json.loads(line)["still"] for line in open(out)} if Path(out).exists() else set()
    todo = [f for f in sorted(Path(stills).glob("*.jpg"))
            if f.stem.split("_")[0] in variants and f.name not in done]

    def ask(f):
        v = variants[f.stem.split("_")[0]]
        try:
            p = {}
            with tempfile.TemporaryDirectory() as tmp:
                for name, spot in (v.get("spots") or {None: None}).items():
                    pic = str(f)
                    if spot:
                        crop(pic, spot["box"], pic := f"{tmp}/{name}.jpg")
                    a = post(args({"state": v}, [pic], spot), timeout=60)
                    p |= {(f"{name}." if spot else "") + k: round(p_yes(x), 3) for k, x in a.items()}
            return {"still": f.name, "p": p}
        except Exception as err:  # noqa: BLE001
            return {"still": f.name, "error": repr(err)}

    with ThreadPoolExecutor(4) as pool, open(out, "a") as o:
        for r in pool.map(ask, todo):
            o.write(json.dumps(r) + "\n")
            o.flush()
            print(r["still"], "error" if "error" in r else "ok", flush=True)


def score(out, labels, variants=None, sure=0.7):
    rows = [json.loads(line) for line in open(out)]
    table = {}  # (camera, key, light) -> [right, wrong, unsure]
    for r in rows:
        if "p" not in r:
            continue
        cam, hour = r["still"][:-4].split("_", 1)
        truth = next((t for lo, hi, t in labels.get(cam, []) if lo <= hour <= hi), None)
        if truth is None:
            continue
        p = r["p"]
        if variants and variants.get(cam, {}).get("facts"):
            p = p | {k: v["p"] for k, v in facts({"state": variants[cam]}, {k: {"noul": x} for k, x in p.items()}, sure).items()}
        seen = lambda q: max([x for k, x in p.items() if k.split(".")[-1] == q], default=0)  # noqa: E731
        light = "night" if seen("night") >= 0.5 else "sun" if seen("sun") >= 0.5 else "day"
        for key, want in truth.items():
            if key not in p:
                continue
            says = "yes" if p[key] >= sure else "no" if p[key] <= 1 - sure else "unsure"
            cell = table.setdefault((cam, key, light), [0, 0, 0, []])
            cell[2 if says == "unsure" else 0 if (says == "yes") == want else 1] += 1
            if says != "unsure" and (says == "yes") != want:
                cell[3].append(hour)
    print(f"{'camera':9} {'question':16} {'light':6} right wrong unsure  wrong at")
    for (cam, key, light), (ok, bad, unsure, where) in sorted(table.items()):
        print(f"{cam:9} {key:16} {light:6} {ok:5} {bad:5} {unsure:6}  {' '.join(where[:6])}")


if __name__ == "__main__":
    if sys.argv[1] == "--score":
        a = sys.argv[2:]
        sure = 0.7
        if "--sure" in a:
            i = a.index("--sure")
            sure, a = float(a[i + 1]), a[:i] + a[i + 2:]
        score(a[0], yaml.safe_load(open(a[1])), yaml.safe_load(open(a[2])) if len(a) > 2 else None, sure)
    else:
        if "--model" in sys.argv:  # your state_checks.model
            describe.MODEL = sys.argv[sys.argv.index("--model") + 1]
        run(yaml.safe_load(open(sys.argv[1])), sys.argv[2], sys.argv[3])
