"""A boxed view's `ask`, worded several ways, on moments you labelled (camera-card#45). PAID: one call
per wording per moment, not counted against the settings' daily limit.

  python3 box_asks.py SETTINGS.yaml VIEW ASKS.yaml MOMENTS_DIR

ASKS.yaml: {name: ask}, or {name: {ask: ..., box: [l, t, r, b]}} to also try showing the model a different
part of the picture than the view's box (the free check still uses the view's). MOMENTS_DIR holds a folder per moment, its pictures as the view sent them
(the full pictures: the box is cut out here), named yes-* when the answer should be yes, no-* when no.
Prints each wording's yes-probability per moment, then how far apart yes and no came out.
"""
import sys
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "custom_components/reolink/describer"))
import describe  # noqa: E402
from box import check  # noqa: E402


def main(settings_path, view, asks_path, moments):
    settings = yaml.safe_load(open(settings_path))
    asks = yaml.safe_load(open(asks_path))
    if not isinstance(asks, dict) or view not in (settings.get("views") or {}):
        sys.exit(f"box_asks: {asks_path} must be {{name: ask}}, and {settings_path} must have a view {view}")
    base = settings["views"][view]
    describe.MODEL = describe.model(settings, base)
    base = {k: v for k, v in base.items() if k not in ("ask", "events")}
    asks = {n: a if isinstance(a, dict) else {"ask": a} for n, a in asks.items()}
    settings["views"] = {n: dict(base, box=a.get("box", base["box"]), events={"yes": {"ask": a["ask"]}})
                         for n, a in asks.items()}
    folders = sorted(d for d in Path(moments).iterdir() if d.is_dir() and d.name.split("-")[0] in ("yes", "no"))
    if not folders:
        sys.exit(f"box_asks: no yes-* or no-* folders in {moments}")
    got = {}
    print(f"{'moment':24}" + "".join(f"{n:>10}" for n in asks))
    for d in folders:
        files = sorted(str(f) for f in d.glob("*.jpg"))
        got[d.name] = {n: check(settings, n, files)[0]["p"]["yes"] for n in asks}
        print(f"{d.name:24}" + "".join(f"{got[d.name][n]:>10.2f}" for n in asks), flush=True)
    print(f"{'lowest yes - highest no':24}" + "".join(
        f"{min((g[n] for m, g in got.items() if m.startswith('yes')), default=1) - max((g[n] for m, g in got.items() if m.startswith('no')), default=0):>10.2f}"
        for n in asks))


if __name__ == "__main__":
    if len(sys.argv) != 5:
        sys.exit(__doc__)
    main(*sys.argv[1:])
