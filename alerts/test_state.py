# /// script
# requires-python = ">=3.13"
# dependencies = ["pyyaml"]
# ///
"""Check camera state facts against example.yaml. Free: the model is never called.

  uv run test_state.py
"""
from pathlib import Path

import yaml

from state import args, check, facts, prob

EXAMPLE = yaml.safe_load((Path(__file__).parent / "example.yaml").read_text())


def yes(**p):
    return {k: {"noul": v} for k, v in p.items()}


def main():
    garage, door = EXAMPLE["cameras"]["garage"], EXAMPLE["cameras"]["doorbell"]

    f = facts(garage, yes(car=0.95, dark=0.9, light=0.05, open=0.1), 0.7)
    assert f["wagon_in_garage"]["says"] == "yes" and f["hatchback_in_garage"]["says"] == "no", f
    assert f["garage_door_open"] == {"p": 0.1, "says": "no"}
    assert list(f) == list(garage["state"]["facts"]), "in settings order"
    f = facts(garage, yes(car=0.9, dark=0.5, light=0.3, open=0.5), 0.7)
    assert f["wagon_in_garage"]["says"] == "not sure" and f["garage_door_open"]["says"] == "not sure"
    assert facts(garage, yes(car=0.05, dark=0.9, light=0, open=0), 0.7)["wagon_in_garage"]["says"] == "no", "no car, any shade"

    # either side of the driveway; a dark car on one side doesn't hide a light one on the other
    f = facts(door, yes(left=0.95, left_light=0.1, right=0.9, right_light=0.95), 0.7)
    assert f["hatchback_out_front"]["says"] == "yes", f
    f = facts(door, yes(left=0.95, left_light=0.1, right=0.02, right_light=0.9), 0.7)
    assert f["hatchback_out_front"]["says"] == "no", f

    assert prob("not x", {"x": 0.25}) == 0.75
    assert abs(prob({"any": ["a", "b"]}, {"a": 0.5, "b": 0.5}) - 0.75) < 1e-9
    assert prob(["a", ["b", "not c"]], {"a": 0.5, "b": 0.5, "c": 0.5}) == 0.125
    for bad in ("nope", {"all": ["a"]}, 3):
        try:
            prob(bad, {"a": 1})
            raise AssertionError(f"{bad!r} must be refused")
        except ValueError:
            pass

    a = args(garage, ["one.jpg"])
    assert a[:2] == ["--file", "one.jpg"] and "--yesno" in a and a[-1].startswith("The scene: Security camera")

    # a misspelt fact is refused before the paid call; a spent budget is refused without one
    paid = []
    post = lambda a, timeout: paid.append(1) or yes(car=1, dark=1, light=0, open=0)  # noqa: E731
    broken = {"cameras": {"g": {"state": {"questions": {"car": "?"}, "facts": {"x": "cra"}}}}}
    try:
        check(broken, "g", ["p.jpg"], post=post)
        raise AssertionError("a misspelt name must be refused")
    except ValueError:
        assert not paid
    out, status = check(EXAMPLE, "garage", ["p.jpg"], post=post, spend=lambda cam: (False, "used up"))
    assert (out, status) == ({"warning": "used up"}, 3) and not paid
    out, status = check(EXAMPLE, "garage", ["p.jpg"], post=post, spend=lambda cam: (True, ""))
    assert status == 0 and out["facts"]["wagon_in_garage"]["says"] == "yes" and paid == [1]
    print("ok")


if __name__ == "__main__":
    main()
