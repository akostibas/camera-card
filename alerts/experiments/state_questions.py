"""Camera state wording experiments (camera-card#6). PAID: one decide call per still.

  python3 state_questions.py VARIANTS.yaml STILLS_DIR OUT.jsonl     ask every question about each still
  python3 state_questions.py --score OUT.jsonl LABELS.yaml          how each wording did, by light

VARIANTS.yaml: {camera prefix: {scene, questions: {key: question}}}. Stills are named
<camera>_<YYYY-MM-DDTHH>.jpg. LABELS.yaml: {camera: [[from hour, to hour, {key: true|false}], ...]},
hours inclusive; a still in no range is left out. Light comes from the scene questions `night`
(infrared) and `sun` (sun or glare in view), as the model answered them.
"""
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from describe import post  # noqa: E402
from state import p_yes  # noqa: E402


def run(variants, stills, out):
    done = {json.loads(line)["still"] for line in open(out)} if Path(out).exists() else set()
    todo = [f for f in sorted(Path(stills).glob("*.jpg"))
            if f.stem.split("_")[0] in variants and f.name not in done]

    def ask(f):
        v = variants[f.stem.split("_")[0]]
        args = ["--file", str(f)] + [x for k, q in v["questions"].items() for x in ("--yesno", f"{k}={q}")]
        try:
            a = post(args + [f"The scene: {v['scene']}"], timeout=60)
            return {"still": f.name, "p": {k: round(p_yes(x), 3) for k, x in a.items()}}
        except Exception as err:  # noqa: BLE001
            return {"still": f.name, "error": repr(err)}

    with ThreadPoolExecutor(4) as pool, open(out, "a") as o:
        for r in pool.map(ask, todo):
            o.write(json.dumps(r) + "\n")
            o.flush()
            print(r["still"], "error" if "error" in r else "ok", flush=True)


def score(out, labels):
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
        light = "night" if p.get("night", 0) >= 0.5 else "sun" if p.get("sun", 0) >= 0.5 else "day"
        for key, want in truth.items():
            if key not in p:
                continue
            says = "yes" if p[key] >= 0.7 else "no" if p[key] <= 0.3 else "unsure"
            cell = table.setdefault((cam, key, light), [0, 0, 0, []])
            cell[2 if says == "unsure" else 0 if (says == "yes") == want else 1] += 1
            if says != "unsure" and (says == "yes") != want:
                cell[3].append(hour)
    print(f"{'camera':9} {'question':16} {'light':6} right wrong unsure  wrong at")
    for (cam, key, light), (ok, bad, unsure, where) in sorted(table.items()):
        print(f"{cam:9} {key:16} {light:6} {ok:5} {bad:5} {unsure:6}  {' '.join(where[:6])}")


if __name__ == "__main__":
    if sys.argv[1] == "--score":
        score(sys.argv[2], yaml.safe_load(open(sys.argv[3])))
    else:
        run(yaml.safe_load(open(sys.argv[1])), sys.argv[2], sys.argv[3])
