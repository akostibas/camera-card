# /// script
# requires-python = ">=3.13"
# dependencies = ["pyyaml", "pillow"]
# ///
"""The same production questions about the same labelled pictures, asked of several decision models. PAID to ask.

  uv run alerts/experiments/compare_models.py ask SETTINGS.yaml OUT.jsonl MODEL[,MODEL...] [--runs 3] [--only KIND]
  uv run alerts/experiments/compare_models.py ask SETTINGS.yaml OUT.jsonl MODEL[,MODEL...] --review DIR
  uv run alerts/experiments/compare_models.py score SETTINGS.yaml OUT.jsonl      free

MODEL is a Gemini decision model, or Jev as jev-1.16.0@896: its pictures' longest side (it bills by picture
size; above ~1000, 16 pictures need its long-context header). Needs GEMINI_API_KEY and TYPESAFE_API_KEY.
Jev is asked at its US-only endpoint, at 1.1 times the price.

Three kinds of case, all from the test library: `clip`, the 16 pictures production sends of each labelled
recording; `empty`, 16 pictures of a recording from after everyone had left; `still`, the garage and curb
spots. SETTINGS.yaml is the household's live file, so the questions and cutoffs are the ones in use. Asking
again skips what OUT.jsonl already has, so a run can be stopped and resumed.

--review asks instead about real alerts, unlabelled: a folder tune_described.py's review and fetch have filled.
Their score is the sentences side by side; look at the pictures where they differ.
"""
import argparse
import base64
import io
import json
import os
import sys
import tempfile
import time
import urllib.error
import urllib.request
import uuid
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import yaml
from PIL import Image

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(HERE), str(ROOT / "alerts"), str(ROOT / "custom_components/reolink"),
                str(ROOT / "custom_components/reolink/describer")]
import state  # noqa: E402
from describe import DECISIONS, decide_request  # noqa: E402
from eval import LIB, labeled_seen, truth  # noqa: E402
from keyframe_pick import _even, pick  # noqa: E402
from message import message, questions, seen  # noqa: E402
from street_questions import TRUTH  # noqa: E402

JEV = "https://api.us.typesafe.ai/v1/systemone"
PRICE = {"gemini": 0.10, "jev": 0.042 * 1.1}  # $ per million tokens in; out is free. Jev is half that until 2027
CLAIM = {"walking a dog": "dog", "pushing a stroller": "stroller", "pulling a cart": "trolley", "delivering a package": "delivery",
         "riding a bike": "bike", "walking by": "walk", "walking up to the house": "porch", "getting into or out of a car": "car",
         "moving trash cans": "trash", "walking": "walk", "jogging": "jog", "standing around": "stand"}


# --- the models ---

def send(url, body, headers):
    req = urllib.request.Request(url, json.dumps(body).encode(), {"Content-Type": "application/json", **headers})
    for wait in (2, 5, 15, None):
        t = time.monotonic()
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                return json.loads(r.read()), time.monotonic() - t
        except urllib.error.HTTPError as err:
            if wait is None or err.code not in (429, 500, 502, 503, 529):
                raise RuntimeError(f"HTTP {err.code}: {err.read()[:300]!r}") from None
        time.sleep(wait)


def ask_gemini(model, args):
    body, took = send(DECISIONS, decide_request(args) | {"model": model}, {"x-goog-api-key": os.environ["GEMINI_API_KEY"]})
    u = body.get("usage") or {}
    return body["answers"], int(u.get("total_tokens") or u.get("total_input_tokens") or 0), took


def ask_jev(model, args):
    model, side = model.split("@")
    req, assets, refs, text = decide_request(args), {}, [], ""
    for block in req["input"]:
        if block["type"] == "text":
            text = block["text"]
            continue
        with Image.open(io.BytesIO(base64.b64decode(block["data"]))) as im:
            im.thumbnail((int(side), int(side)), Image.Resampling.LANCZOS)
            buf = io.BytesIO()
            im.convert("RGB").save(buf, "JPEG", quality=92)
        refs.append(ref := str(uuid.uuid4()))
        assets[ref] = {"type": "image", "format": "jpg", "data_base64": base64.b64encode(buf.getvalue()).decode()}
    qs = {k: q | ({"criteria": dict.fromkeys(q["criteria"])} if "criteria" in q else {}) for k, q in req["questions"].items()}
    head = {"Authorization": f"Bearer {os.environ['TYPESAFE_API_KEY']}", "TypeSafe-Danger-Zone-Images": "true"}
    if int(side) > 1000 and len(refs) > 1:
        head["TypeSafe-Danger-Zone-Long-Context"] = "true"
    body, took = send(JEV, {"model": model, "state": {"scene": text, "images": refs}, "assets": assets, "questions": qs}, head)
    return body["answers"], body["usage"]["input_tokens"], took


def normal(answers):
    """Answers as describe.post() hands them on: a yes/no gets its answer, and Jev's a confidence like Gemini's."""
    out = {}
    for k, a in answers.items():
        a = dict(a)
        if "noul" in a:
            a["answer"] = "yes" if a["noul"] >= 0.5 else "no"
            a.setdefault("confidence", max(a["noul"], 1 - a["noul"]))
        out[k] = a
    return out


# --- the cases ---

def recordings(settings):
    for rec in sorted(p.parent for v in ("street", "gate_and_shed") for p in (LIB / v).glob("*/clip.yaml")):
        pics = sorted(rec.glob("k*.jpg"), key=lambda p: int(p.stem[1:]))
        notes = [yaml.safe_load(p.with_suffix(".yaml").read_text()) for p in pics]
        yield rec, pics, notes, settings["views"][rec.parent.name]


def people_in(rec):
    """Every picture number a note puts a person in."""
    clip = yaml.safe_load((rec / "clip.yaml").read_text())
    return [int(k[1:]) for n in clip.get("notes", []) for p in n.get("people") or [] for k in p.get("pictures", [])]


def cases(settings, tmp):
    """(kind, name, view, args): one paid call each, exactly as production would ask it."""
    for rec, pics, notes, cfg in recordings(settings):
        name = f"{rec.parent.name}/{rec.name}"
        on = [tuple(w) for w in yaml.safe_load((rec / "clip.yaml").read_text())["seen"]] or labeled_seen(notes)
        yield "clip", name, questions(cfg, [str(pics[i]) for i in pick([n["time"] for n in notes], on, 16)])
        last = max(people_in(rec), default=0)
        tail = pics[last + 25:]  # well clear of the last sighting: the notes' doubts are all sooner than that
        if last and len(tail) >= 16:
            yield "empty", name, questions(cfg, [str(tail[i]) for i in _even(list(range(len(tail))), 16)])
    for view, folders in (("doorbell", ["stills"]), ("garage", ["stills", "garage14"])):
        cfg = settings["views"][view]
        for f in sorted(f for d in folders for f in (LIB / "state" / d).glob(f"{view}_*.jpg")):
            if not label(view, f.stem.split("_")[1]):
                continue
            for spot_name, spot in (cfg["state"].get("spots") or {None: None}).items():
                pic = str(f)
                if spot:
                    state.crop(pic, spot["box"], pic := f"{tmp}/{f.stem}-{spot_name}.jpg")
                yield "still", f"{f.stem}{'/' + spot_name if spot else ''}", state.args(cfg, [pic], spot)


def moments(settings, review):
    """Each fetched alert, asked what production would ask of its view."""
    for d in sorted(p.parent for p in review.glob("ch*/*/said.json")):
        said, pics = json.loads((d / "said.json").read_text()), sorted(str(f) for f in d.glob("k*.jpg"))
        view = (said.get("why") or {}).get("view") or next(
            (v for f in d.parent.glob("*/said.json") if (v := (json.loads(f.read_text()).get("why") or {}).get("view"))), None)
        if pics and view:
            pics = pics[::(len(pics) + 15) // 16]
            yield "moment", f"{view}/{d.parent.name}/{d.name}", questions(settings["views"][view], pics)


LABELS = {}


def label(view, hour):
    if not LABELS:
        for v, f in (("doorbell", "labels5.yaml"), ("garage", "labels.yaml")):
            LABELS[v] = yaml.safe_load((LIB / "state" / f).read_text())[v]
    return next((t for lo, hi, t in LABELS[view] if lo <= hour <= hi), None)


def ask(a):
    settings = yaml.safe_load(a.settings.read_text())
    have = {(r["model"], r["kind"], r["name"], r["run"]) for r in load(a.out)}
    with tempfile.TemporaryDirectory() as tmp, ThreadPoolExecutor(6) as pool, open(a.out, "a") as out:
        jobs = [(m, kind, name, run, args) for kind, name, args in
                (moments(settings, a.review) if a.review else cases(settings, tmp)) if a.only in (None, kind)
                for m in a.models.split(",") for run in range(a.runs if kind == "clip" else 1) if (m, kind, name, run) not in have]
        jobs = jobs[: a.limit]
        print(f"{len(jobs)} calls to make, {len(have)} already saved", file=sys.stderr)

        def one(job):
            m, kind, name, run, args = job
            r = {"model": m, "kind": kind, "name": name, "run": run}
            if kind == "moment":
                r["trigger"] = json.loads((a.review / name.split("/", 1)[1] / "said.json").read_text())["trigger"]
            try:
                answers, tokens, took = (ask_jev if m.startswith("jev") else ask_gemini)(m, args)
                return r | {"tokens": tokens, "took": round(took, 3), "answers": answers}
            except Exception as err:  # noqa: BLE001
                return r | {"error": repr(err)[:400]}

        bad = 0
        for r in pool.map(one, jobs):
            if "error" in r:
                bad += 1
                print(r["model"], r["kind"], r["name"], r["error"], file=sys.stderr)
                continue
            out.write(json.dumps(r) + "\n")
            out.flush()
    print(f"done, {bad} failed", file=sys.stderr)


def load(path):
    return [json.loads(line) for line in open(path)] if path.exists() else []


# --- the scores ---

def claims(cfg, a, t):
    """What the street sentence would say people were doing, as message._tally decides it."""
    tally = cfg["tally"]
    out = {CLAIM[act] for i, act in enumerate(tally["things"], 1)
           if a[f"thing{i}"]["choice"].startswith("yes") and a[f"thing{i}"]["confidence"] >= t["thing_sure"]}
    for key in ("where", "pace"):
        act = {q: act for act, q in tally[key].items()}.get(a[key]["choice"])
        if act and a[key]["confidence"] >= t["act_sure"]:
            out.add(CLAIM[act])
    return out


def split(yes, no):
    """How cleanly a cutoff could part real from not: lowest real, highest not, and the fewest mistakes any cutoff makes."""
    cuts = sorted({0.0, 1.01, *yes, *no})
    wrong, at = min(((sum(y < c for y in yes) + sum(n >= c for n in no)), c) for c in cuts)
    return f"real {min(yes, default=0):.2f}+ ({len(yes)}), not {max(no, default=0):.2f}- ({len(no)}), best cutoff {at:.2f} makes {wrong} mistakes"


def side_by_side(settings, by):
    """What each model would have an alert say, for the moments of --review; * where they don't agree."""
    said = defaultdict(dict)
    for m, rows in by.items():
        for r in rows:
            if r["kind"] == "moment":
                view = r["name"].split("/")[0]
                said[r["name"]][m] = message(settings["views"][view], settings["thresholds"], r["answers"], r["trigger"], 16)
    for name, texts in sorted(said.items()):
        same = len(set(texts.values())) == 1
        print(f"{' ' if same else '*'} {name}: " + (next(iter(texts.values())) if same else ""))
        for m, text in () if same else texts.items():
            print(f"      {m}: {text}")


def score(a):
    settings = yaml.safe_load(a.settings.read_text())
    t, views, sure = settings["thresholds"], settings["views"], settings["state_checks"]["sure"]
    by = defaultdict(list)
    for r in load(a.out):
        by[r["model"]].append(r | {"answers": normal(r["answers"])})
    side_by_side(settings, by)
    for m, rows in by.items():
        if not any(r["kind"] != "moment" for r in rows):
            continue
        print(f"\n# {m}")
        for kind in ("clip", "empty", "still"):
            if mine := [r for r in rows if r["kind"] == kind]:
                tok = sum(r["tokens"] for r in mine) / len(mine)
                took = sorted(r["took"] for r in mine)
                print(f"{kind}: {len(mine)} calls, {tok:,.0f} tokens and ${tok * PRICE[m.split('-')[0]] / 1e6:.5f} each, "
                      f"{took[len(took) // 2]:.2f}s typical, {took[int(len(took) * 0.95)]:.2f}s slowest 5%")
        things, person, missed, invented, count, vehicles = defaultdict(lambda: ([], [])), ([], []), 0, 0, [0, 0, 0], []
        lines = []
        for r in sorted((r for r in rows if r["kind"] == "clip"), key=lambda r: (r["name"], r["run"])):
            view, rec = r["name"].split("/")
            ans, cfg, n = r["answers"], views[view], truth(LIB / r["name"])[0]
            text = message(cfg, t, ans, "Person", 16)
            note = ""
            person[0 if n else 1].append(ans["person"]["noul"])
            if view == "street":
                need, ok = TRUTH[rec]
                got = claims(cfg, ans, t)
                ok = ok | {"walk"} | ({"stand"} if "car" in need else set())
                miss, inv = need - got - ({"walk"} if got else set()), got - need - ok
                missed, invented = missed + len(miss), invented + len(inv)
                note = "".join([f"  MISSED {sorted(miss)}" if miss else "", f"  INVENTED {sorted(inv)}" if inv else ""])
                for i, act in enumerate(cfg["tally"]["things"], 1):
                    p = next(v for k, v in ans[f"thing{i}"]["probabilities"].items() if k.startswith("yes"))
                    things[CLAIM[act]][0 if CLAIM[act] in need else 1].append(p)
                c = ans["count"]
                count[2 if c["confidence"] < t["sure"] else 0 if c["choice"] == str(n) else 1] += 1
            lines.append(f"  {r['name'][:-3]} #{r['run']} ({n}): {text}{note}")
        print(f"street activities over {sum(r['kind'] == 'clip' and r['name'].startswith('street') for r in rows)} answers: "
              f"{missed} missed, {invented} invented; headcount {count[0]} right, {count[1]} wrong, {count[2]} not sure")
        every = ([], [])
        for name, (yes, no) in things.items():
            every[0].extend(yes)
            every[1].extend(no)
            print(f"  {name:9} {split(yes, no)}" if yes else f"  {name:9} never real; highest {max(no):.2f}")
        print(f"  all       {split(*every)}")
        for r in rows:
            if r["kind"] == "empty":
                person[1].append(r["answers"]["person"]["noul"])
        print(f"anyone there: {split(*person)}")
        empty = [r for r in rows if r["kind"] == "empty"]
        alarm = [seen(r["answers"], t)["person"] for r in empty]
        print(f"  empty scenes: {alarm.count('no')} called a false alarm, {alarm.count(None)} not sure, {alarm.count('yes')} said someone was there")
        for r in empty:
            said = message(views[r["name"].split("/")[0]], t, r["answers"], "Person", 16)
            if "false alarm" not in said:
                lines.append(f"  EMPTY {r['name']}: {said}")
        table, facts = defaultdict(lambda: [0, 0, 0]), defaultdict(lambda: ([], []))
        for r in rows:
            if r["kind"] != "still":
                continue
            stem, _, spot = r["name"].partition("/")
            view, hour = stem.split("_")
            for q, ans in r["answers"].items():
                want = label(view, hour).get(f"{spot}.{q}" if spot else q)
                if want is None:
                    continue
                p, key = ans["noul"], f"{view} {spot} {q}".replace("  ", " ")
                facts[key][0 if want else 1].append(p)
                table[key][2 if 1 - sure < p < sure else 0 if (p >= sure) == want else 1] += 1
        for key, (ok, bad, unsure) in sorted(table.items()):
            print(f"  {key:20} {ok:3} right {bad:2} wrong {unsure:2} not sure   {split(*facts[key])}")
        if a.lines:
            print("\n".join(lines))


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    for name in ("ask", "score"):
        s = sub.add_parser(name)
        s.add_argument("settings", type=Path)
        s.add_argument("out", type=Path)
        if name == "ask":
            s.add_argument("models")
            s.add_argument("--runs", type=int, default=3, help="times to ask about each recording; everything else once")
            s.add_argument("--only", choices=["clip", "empty", "still"])
            s.add_argument("--review", type=Path, help="a folder of real alerts to ask about instead")
            s.add_argument("--limit", type=int, help="stop after this many calls")
        else:
            s.add_argument("--lines", action="store_true", help="also every sentence")
    a = p.parse_args()
    {"ask": ask, "score": score}[a.cmd](a)


if __name__ == "__main__":
    main()
