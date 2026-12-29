# /// script
# requires-python = ">=3.13"
# dependencies = ["pyyaml", "pillow"]
# ///
"""Check view boxes against example.yaml. Free: the model is never called.

  uv run test_box.py
"""
import tempfile
import sys
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "custom_components/reolink/describer"))
from PIL import Image

from box import check  # noqa: E402

EXAMPLE = yaml.safe_load((Path(__file__).parent / "example.yaml").read_text())


def main():
    with tempfile.TemporaryDirectory() as tmp:
        pics = [str(Path(tmp, f"{i}.jpg")) for i in range(3)]
        for p in pics:
            Image.new("RGB", (200, 100)).save(p)
        seen, spent = [], []

        def post(a, timeout):
            files = [a[i + 1] for i, x in enumerate(a) if x == "--file"]
            with Image.open(files[0]) as im:
                seen.append((len(files), im.size, [a[i + 1] for i, x in enumerate(a) if x == "--yesno"]))
            return {"parks": {"noul": 0.8}}

        spend = lambda view: spent.append(view) or (True, "")  # noqa: E731
        out, status = check(EXAMPLE, "parking", pics, post=post, spend=spend)
        assert (out, status) == ({"yes": {"parks": True}, "p": {"parks": 0.8}}, 0), out
        ask = EXAMPLE["views"]["parking"]["events"]["parks"]["ask"]
        assert spent == ["parking"] and seen == [(3, (50, 25), ["parks=" + ask])], \
            "one call, every picture, only the box, only the events with a question"

        out, _ = check(EXAMPLE, "parking", pics, post=lambda a, timeout: {"parks": {"noul": 0.2}}, spend=spend)
        assert out == {"yes": {"parks": False}, "p": {"parks": 0.2}}
        assert check(EXAMPLE, "parking", [], post=post, spend=spend) == ({"yes": {"parks": False}, "p": {"parks": None}}, 0)
        assert len(spent) == 2, "no pictures, no call"
        free = {"views": {"m": {"box": [0, 0, 1, 1], "events": {"near": {"name": "Someone near"}}}}}
        assert check(free, "m", pics, post=post, spend=spend) == ({"yes": {}, "p": {}}, 0) and len(spent) == 2, \
            "nothing to ask, nothing paid"
        old = {"views": {"m": {"box": [0, 0, 1, 1], "ask": "In the box?"}}}  # COMPAT: a lone ask, until 2027-01-04
        out, _ = check(old, "m", pics, post=lambda a, timeout: {"yes": {"noul": 0.9}}, spend=spend)
        assert out == {"yes": {"yes": True}, "p": {"yes": 0.9}}, out

        wide = {"views": {"m": {"box": [0, 0, 0.25, 0.25], "ask_box": [0, 0, 0.5, 1], "events": {"parks": {"name": "P", "ask": "?"}}}}}
        seen.clear()
        check(wide, "m", pics, post=post, spend=spend)
        assert seen[0][1] == (100, 100), "the model sees ask_box, not the tight box (#61)"

        two = {"thresholds": {"sure": 0.5}, "views": {"m": {"box": [0, 0, 1, 1], "events": {
            "mail": {"name": "The mail came", "ask": ["A carrier?", "At the box?"], "sure": 0.45}, "opened": {"name": "O", "ask": "Open?"}}}}}
        for walks_by, came in ((0.38, False), (0.46, True)):  # each question answered apart, in one call
            sent = []
            out, _ = check(two, "m", pics, spend=spend, post=lambda a, timeout: sent.append([a[i + 1] for i, x in enumerate(a) if x == "--yesno"]) or {
                "mail": {"noul": 0.7}, "mail_1": {"noul": walks_by}, "opened": {"noul": 0.46}})  # noqa: B023
            assert sent == [["mail=A carrier?", "mail_1=At the box?", "opened=Open?"]], sent
            assert out == {"yes": {"mail": came, "opened": False}, "p": {"mail": walks_by, "opened": 0.46}}, "all must be yes, by its own sure"

        out, status = check(EXAMPLE, "parking", pics, post=post, spend=lambda view: (False, "used up"))
        assert (out, status) == ({"warning": "used up"}, 3)
        bad = {"views": {"p": {"box": [0.5, 0, 0.2, 1], "ask": "?"}}}
        n = len(spent)
        try:
            check(bad, "p", pics, post=post, spend=spend)
            raise AssertionError("a backwards box must be refused")
        except ValueError:
            assert len(spent) == n, "before any spend"
    print("boxes: ok")


if __name__ == "__main__":
    main()
