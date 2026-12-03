# /// script
# requires-python = ">=3.13"
# dependencies = ["pyyaml", "pillow"]
# ///
"""Check view boxes against example.yaml. Free: the model is never called.

  uv run test_box.py
"""
import tempfile
from pathlib import Path

import yaml
from PIL import Image

from box import check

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
                seen.append((len(files), im.size, a[a.index("--yesno") + 1]))
            return {"in_box": {"noul": 0.8}}

        spend = lambda view: spent.append(view) or (True, "")  # noqa: E731
        out, status = check(EXAMPLE, "parking", pics, post=post, spend=spend)
        assert (out, status) == ({"yes": True, "p": 0.8}, 0), out
        assert spent == ["parking"] and seen == [(3, (50, 25), "in_box=" + EXAMPLE["views"]["parking"]["ask"])], \
            "one call, every picture, only the box"

        out, _ = check(EXAMPLE, "parking", pics, post=lambda a, timeout: {"in_box": {"noul": 0.2}}, spend=spend)
        assert out == {"yes": False, "p": 0.2}
        assert check(EXAMPLE, "parking", [], post=post, spend=spend) == ({"yes": False, "p": None}, 0)
        assert len(spent) == 2, "no pictures, no call"

        out, status = check(EXAMPLE, "parking", pics, post=post, spend=lambda view: (False, "used up"))
        assert (out, status) == ({"warning": "used up"}, 3)
        bad = {"views": {"p": {"box": [0.5, 0, 0.2, 1], "ask": "?"}}}
        try:
            check(bad, "p", pics, post=post, spend=spend)
            raise AssertionError("a backwards box must be refused")
        except ValueError:
            assert len(spent) == 2, "before any spend"
    print("boxes: ok")


if __name__ == "__main__":
    main()
