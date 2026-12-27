# /// script
# requires-python = ">=3.13"
# dependencies = ["pyyaml"]
# ///
"""Check the alert wording rules against example.yaml. Free: the model is never called.

  uv run test_message.py
"""
import json
import sys
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "custom_components/reolink/describer"))

from describe import KEEP_DAYS, add_usage, budget, decide_request, describe, describe_unpushed, model  # noqa: E402
from message import message, questions  # noqa: E402

EXAMPLE = yaml.safe_load((Path(__file__).parent / "example.yaml").read_text())
T, CAMERAS = EXAMPLE["thresholds"], EXAMPLE["views"]


def render(camera, answers, trigger="Person"):
    return message(CAMERAS[camera], T, answers, trigger)


def q(value, confidence):
    return {"answer": value, "choice": value, "confidence": confidence}


def doing(camera, key="act", **yes):
    """Activity answers: 'no' to everything except the named ones, e.g. doing("side_yard", going_into_the_shed=0.9)."""
    want = {k.replace("_", " "): c for k, c in yes.items()}
    acts = CAMERAS[camera]["actions_list" if key == "act" else "vehicle_actions_list"]
    assert set(want) <= set(acts), set(want) - set(acts)
    return {f"{key}{i}": q("yes", want[act]) if act in want else q("no", 0.9) for i, act in enumerate(acts, 1)}


def demo():
    garage, yard, crawl, door = "garage", "side_yard", "crawl_space", "front_step"
    quiet = {"person": q("no", 0.9), "count": q("0", 0.9), "ages": q("nobody", 0.9),
             "animal": q("no", 0.9), "kind": q("other", 0.5), "door": q("no", 0.9),
             "vmove": q("no", 0.9)}
    no_car = {"first": q("no", 0.8), "last": q("no", 0.8), "move": q("no car there", 0.8), "shade": q("no car there", 0.9)}
    adult = {"person": q("yes", 0.97), "count": q("1", 0.9), "ages": q("adults", 0.9),
             "men": q("cannot tell", 0.6), "women": q("cannot tell", 0.6)}
    parked = {"first": q("yes", 0.9), "last": q("yes", 0.9), "move": q("stays still", 0.9), "shade": q("light", 0.8)}

    # Garage empty and nothing moving: the vehicle the camera saw isn't there.
    empty = {**quiet, **doing(garage), **no_car}
    assert render(garage, empty, "Vehicle") == "Vehicle detected, but it looks like a false alarm."
    # Before and after disagree with the direction of travel: say nothing about a car.
    odd = {**empty, "first": q("no", 0.7), "last": q("yes", 0.6), "door": q("yes", 0.8)}
    assert render(garage, odd, "Vehicle") == "Vehicle detected, but it looks like a false alarm. The garage door is open."
    # A parked car on its own is not news, but is worth a line next to other news.
    assert render(garage, {**empty, **parked}, "Vehicle") == "Vehicle detected, but it looks like a false alarm."
    walked_out = {**quiet, **adult, **doing(garage, walking_out=0.8, closing_the_garage_door=0.7), **parked}
    assert render(garage, walked_out) == "An adult is walking out and closing the garage door. A car is parked inside."

    arriving = {**quiet, **adult, **doing(garage, walking_in=0.7), "door": q("yes", 0.8),
                "first": q("no", 0.63), "last": q("yes", 0.88), "move": q("gets closer to the camera", 0.86), "shade": q("light", 0.72)}
    assert render(garage, arriving) == "An adult is walking in. The hatchback is pulling into the garage. The garage door is open."
    leaving = {**empty, "first": q("yes", 0.93), "last": q("no", 0.91), "move": q("gets farther from the camera", 0.93), "shade": q("dark", 0.85)}
    assert render(garage, leaving, "Vehicle") == "The wagon is pulling out of the garage."
    unsure = {**leaving, "last": q("no", 0.55), "shade": q("dark", 0.5)}
    assert render(garage, unsure, "Vehicle") == "A car may be pulling out of the garage."

    # Two things at once, said in the order they happen, not the order of confidence.
    both = {**adult, **doing(yard, leaving_through_the_gate=0.91, coming_out_of_the_shed=0.65)}
    assert render(yard, both) == "An adult is coming out of the shed and leaving through the gate."
    # At most two, the most confident ones.
    three = {**adult, **doing(yard, leaving_through_the_gate=0.9, coming_out_of_the_shed=0.8, walking_from_the_house=0.7)}
    assert render(yard, three) == "An adult is coming out of the shed and leaving through the gate."
    assert render(yard, {**adult, **doing(yard, leaving_through_the_gate=0.55)}) == "An adult is maybe leaving through the gate."
    # Only the generic fallback is true, then not even that.
    assert render(yard, {**adult, **doing(yard, standing_or_working_in_the_yard=0.9)}) == "An adult is standing or working in the yard."
    assert render(yard, {**adult, **doing(yard)}) == "An adult was spotted."
    # Men and women are named only when both counts are sure and add up to the headcount.
    leave = doing(yard, leaving_through_the_gate=0.9)

    def sexes(men, women, count="1", c=0.9):
        return {**adult, "count": q(count, 0.9), "men": q(men, c), "women": q(women, c), **leave}
    assert render(yard, sexes("1", "0")) == "A man is leaving through the gate."
    assert render(yard, sexes("0", "1")) == "A woman is leaving through the gate."
    assert render(yard, sexes("0", "1", c=0.65)) == "An adult is leaving through the gate."
    assert render(yard, sexes("1", "1", "2")) == "A man and a woman are leaving through the gate."
    assert render(yard, sexes("2", "0", "2")) == "2 men are leaving through the gate."
    assert render(yard, sexes("2", "1", "3")) == "2 men and a woman are leaving through the gate."
    assert render(yard, sexes("1", "0", "2")) == "2 adults are leaving through the gate."
    assert render(yard, sexes("3 or more", "0", "3")) == "3 adults are leaving through the gate."
    assert render(yard, sexes("0", "0", "5 or more")) == "5 or more adults are leaving through the gate."
    family = {"person": q("yes", 0.9), "count": q("2", 0.8), "ages": q("adults and kids", 0.8),
              "men": q("1", 0.9), "women": q("0", 0.9), **doing(yard, leaving_through_the_gate=0.75)}
    assert render(yard, family) == "2 people, adults and kids, are leaving through the gate."
    assert render(yard, {**family, "count": q("2", 0.4), "ages": q("adults", 0.4)}) == "Someone is leaving through the gate."

    tech = {**quiet, **adult, **doing(crawl, working_on_equipment_or_wiring=0.8)}
    assert render(crawl, tech) == "An adult is working on equipment or wiring."
    pest = {**quiet, **doing(crawl), "animal": q("yes", 0.9)}
    assert render(crawl, {**pest, "kind": q("rat", 0.8)}, "Animal") == "There is a rat."
    assert render(crawl, {**pest, "kind": q("opossum", 0.4)}, "Animal") == "There is an animal, maybe an opossum."
    assert render(crawl, {**pest, "kind": q("other", 0.9)}, "Animal") == "There is an animal."
    # "False alarm" is about what set the camera off: a cat seen on an animal alert is real, even with nobody there.
    assert render(crawl, {**quiet, **doing(crawl)}, "Animal") == "Animal detected, but it looks like a false alarm."
    assert render(crawl, {**quiet, **doing(crawl), "animal": q("yes", 0.6)}, "Person") == "There is an animal."
    # A view with no animal list still says a sure one, when nothing else is news (the backyard cats, 2026-12-03).
    cat = {**quiet, **doing(yard), "animal": q("yes", 0.95)}
    assert render(yard, cat, "Animal") == "There is an animal."
    assert render(yard, {**cat, "animal": q("yes", 0.4)}, "Animal") == "Animal detected."
    assert render(yard, {**cat, **adult, **doing(yard, leaving_through_the_gate=0.8)}) == "An adult is leaving through the gate."
    # Motion is a false alarm only when the model is sure nothing at all is there.
    assert render(yard, {**quiet, **doing(yard)}, "Motion") == "Motion detected, but it looks like a false alarm."
    assert render(yard, {**quiet, **doing(yard), "vmove": q("yes", 0.7)}, "Motion") == "Motion detected."

    # About nothing, so people can silence it (camera-card#78): stricter than the words.
    from message import worded

    def nothing(camera, answers, trigger="Person"):
        text, silent = worded(CAMERAS[camera], T, answers, trigger)
        assert not silent or "looks like a false alarm" in text, "never silent about anything the words don't call one"
        return silent
    bare = {**quiet, **doing(crawl)}
    assert nothing(crawl, bare) and nothing(crawl, bare, "Animal") and nothing(crawl, bare, "Motion")
    assert not nothing(crawl, {**bare, "person": q("no", 0.6)}), "not sure"
    assert not nothing(crawl, {**bare, "animal": q("no", 0.6)}), "surely no person, but what set it off could be a rat"
    assert not nothing(crawl, None) and not nothing(crawl, pest), "not asked; an animal"
    assert nothing(garage, empty) and not nothing(garage, {**empty, "door": q("yes", 0.8)}), "an open garage door is news"

    # Doorbell: one activity only, and a delivery needs more than a lukewarm yes.
    visit = {**adult, **doing(door, delivering_a_package=0.69, here_for_maintenance_or_repair_work=0.62, waiting_at_the_door=0.86)}
    assert render(door, visit) == "An adult is here for maintenance or repair work."
    courier = {**adult, **doing(door, delivering_a_package=0.9, here_for_maintenance_or_repair_work=0.62)}
    assert render(door, courier) == "An adult is delivering a package."

    # Street: only a vehicle that moves is news, named as far as the model is sure.
    street = "street"
    tally = CAMERAS[street]["tally"]

    def seen_doing(n="1", where="walking by", pace="walking", **things):
        """Tally answers: each thing 'no' unless named with its confidence, one pick for where and pace."""
        want = {k.replace("_", " "): c for k, c in things.items()}
        assert set(want) <= set(tally["things"]), set(want) - set(tally["things"])
        return {"person": q("yes", 0.97), "count": q(n, 0.8),
                "where": q(tally["where"][where], 0.8), "pace": q(tally["pace"][pace], 0.8),
                **{f"thing{i}": q("yes it is clearly visible", want[t]) if t in want else q("no there is none", 0.9)
                   for i, t in enumerate(tally["things"], 1)}}
    nobody = {**seen_doing(), "person": q("no", 0.9)}

    def traffic(kind, sure=0.9, moving=("yes", 0.9), **yes):
        return {**nobody, "vmove": q(*moving), "vkind": q(kind, sure), **doing(street, "vact", **yes)}
    # Traffic going past is never news, but it is no false alarm either: a vehicle was there.
    assert render(street, traffic("pickup truck", passing_by=0.9), "Vehicle") == "Vehicle detected."
    vkind = next(x for x in questions(CAMERAS[street], ["a.jpg"]) if x.startswith("vkind="))
    assert vkind.startswith("vkind=What kind of vehicle is doing something other than passing by?:car,")
    assert render(street, traffic("trash truck", collecting_the_trash=0.8, passing_by=0.9), "Vehicle") == "A trash truck is collecting the trash."
    assert render(street, traffic("van", 0.3, parking_at_the_near_curb=0.7), "Vehicle") == "A vehicle is parking at the near curb."
    assert render(street, traffic("other", pulling_away_from_the_far_curb=0.5), "Vehicle") == "A vehicle is maybe pulling away from the far curb."
    assert render(street, traffic("car"), "Vehicle") == "Vehicle detected."
    no_list = {k: v for k, v in CAMERAS[street].items() if k != "vehicle_actions_list"}
    assert message(no_list, T, traffic("car"), "Vehicle") == "A car was spotted."
    # One vehicle does one thing: the surest, however many the model says yes to.
    both_curbs = traffic("car", parking_at_the_near_curb=0.76, parking_at_the_far_curb=0.69, passing_by=0.74)
    assert render(street, both_curbs, "Vehicle") == "A car is parking at the near curb."
    still = traffic("no vehicle moves", moving=("no", 0.9))
    assert render(street, still, "Vehicle") == "Vehicle detected, but it looks like a false alarm."
    # People in the street: counted, with what they did. A thing needs a near-certain yes (#14).
    def people(**kw):
        return render(street, {**still, **seen_doing(**kw)})
    assert people() == "1 person: walking by."
    assert people(n="2", walking_a_dog=0.98, pushing_a_stroller=0.96) == "2 people: walking a dog; pushing a stroller."
    assert people(pulling_a_cart=0.93, delivering_a_package=0.86) == "1 person: pulling a cart.", "0.86 was an invented one"
    # Walking by is said only alone; the same activity from two questions is said once.
    assert people(n="2", walking_a_dog=0.97, where="walking up to the house") == "2 people: walking a dog; walking up to the house."
    assert people(riding_a_bike=0.93, pace="riding a bike") == "1 person: riding a bike."
    assert people(n="0", pace="jogging") == "Someone: jogging."
    assert render(street, {**still, **seen_doing(), "where": q("no such place", 0.9)}) == "1 person was spotted."
    driver = {**traffic("car", pulling_away_from_the_near_curb=0.8), **seen_doing(where="getting into or out of a car")}
    assert render(street, driver) == "1 person: getting into or out of a car. A car is pulling away from the near curb."

    # Model down: plain wording.
    assert render(door, None) == "Someone is at the door."
    assert render(crawl, None) == "Person detected."

    # No pictures: the model is not asked. Model fails: plain wording. Model answers: its sentence.
    def fail(cfg, files):
        raise TimeoutError
    assert describe(EXAMPLE, crawl, "Animal", [], ask=None)[0] == "Animal detected."
    assert describe(EXAMPLE, door, "0", ["a.jpg"], ask=fail)[0] == "Someone is at the door."
    assert describe(EXAMPLE, crawl, "Person", ["a.jpg"], ask=lambda cfg, files: tech)[0] == "An adult is working on equipment or wiring."
    seen = []
    describe(EXAMPLE, crawl, "Person", [f"{i}.jpg" for i in range(75)], ask=lambda cfg, files: seen.extend(files) or tech)
    assert len(seen) == 15 and seen[:2] == ["0.jpg", "5.jpg"]
    # Not pushed: described only when the camera's list names it, and only kept when there is something to say.
    passing = traffic("car", parking_at_the_near_curb=0.9)

    def unpushed(camera, trigger, answers=passing, files=("a.jpg",), **kw):
        return describe_unpushed(EXAMPLE, camera, trigger, list(files), ask=lambda cfg, files: answers, **kw)[:2]
    assert unpushed(street, "Vehicle") == ("A car is parking at the near curb.", 0)
    assert unpushed(street, "Motion") == ("", 0), "only what the list names"
    assert unpushed(crawl, "Animal", pest) == ("", 0), "cameras describe on push unless told otherwise"
    assert unpushed(crawl, "Animal", pest, anyway=True)[0], "auto-tuning's call is kept whatever the list says"
    assert unpushed(street, "Vehicle", files=()) == ("", 0)
    assert unpushed(street, "Vehicle", still, files=("a.jpg", "b.jpg")) == ("Vehicle detected, but it looks like a false alarm.", 0)
    assert unpushed(street, "Vehicle", still) == ("", 0), "one picture can't show a car moving, so can't rule one out"
    assert describe_unpushed(EXAMPLE, street, "Vehicle", ["a.jpg"], ask=fail)[:2] == ("", 0), "plain wording is not worth keeping"
    motion = {**EXAMPLE, "views": {street: {**CAMERAS[street], "captions": {"vehicle": 15, "motion": 15}}}}
    assert describe_unpushed(motion, street, "Motion", ["a.jpg"], ask=lambda cfg, files: passing)[:2] == ("A car is parking at the near curb.", 0)

    # The day's limit: the first call refused carries the warning, later ones are just plain, tomorrow starts over.
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        spend = budget(f"{d}/count", 2, "2026-11-20")
        assert unpushed(street, "Vehicle", spend=spend) == ("A car is parking at the near curb.", 0)
        assert describe(EXAMPLE, crawl, "Person", ["a.jpg"], ask=lambda cfg, files: tech, spend=spend)[0] == "An adult is working on equipment or wiring."
        warning = "Descriptions have stopped until tomorrow: today's limit of 2 is used up. Street used the most (1)."
        assert describe(EXAMPLE, crawl, "Person", ["a.jpg"], ask=fail, spend=spend)[0] == f"Person detected. {warning}"
        assert describe(EXAMPLE, crawl, "Person", ["a.jpg"], ask=fail, spend=spend)[0] == "Person detected."
        assert unpushed(street, "Vehicle", spend=spend) == ("", 0)
        assert unpushed(street, "Vehicle", spend=budget(f"{d}/count", 2, "2026-11-21")) == ("A car is parking at the near curb.", 0)
        assert unpushed(street, "Vehicle", spend=budget(f"{d}/other", 0, "2026-11-20")) == (warning.replace("of 2", "of 0").replace("(1)", "(0)"), 3)

    # What the model saw, for auto-tuning: sure answers only, all None when it wasn't asked.
    from message import seen as saw
    assert describe(EXAMPLE, crawl, "Person", ["a.jpg"], ask=lambda cfg, files: tech)[1]["person"] == "yes"
    assert describe(EXAMPLE, crawl, "Person", ["a.jpg"], ask=fail)[1] == {"person": None, "vehicle": None, "animal": None}
    assert describe(EXAMPLE, crawl, "Person", ["a.jpg"], ask=lambda cfg, files: bare)[4] is True
    assert describe(EXAMPLE, crawl, "Person", ["a.jpg"], ask=fail)[4] is False, "the model is down: alerts still go out"
    assert saw(still, T)["vehicle"] == "no"
    assert "animal=Is an animal visible in any image?" in questions(CAMERAS[street], ["a.jpg"]), "asked even where not reported"

    # One picture is a snapshot; several are footage, and the model is told they are in order.
    assert questions(CAMERAS[door], ["a.jpg"])[-1] == CAMERAS[door]["scene"]
    # a view's own kinds (camera-card#44): only those asked for, in the same call, as a chance of yes
    own = {**CAMERAS[crawl], "events": {"rat": {"name": "Rat", "from": "animal", "ask": "A rat?"}, "bug": {"ask": "A bug?"}}}
    assert "ev_rat=A rat?" in questions(own | {"ask_events": ["rat"]}, ["a.jpg"]) and not any(
        x.startswith("ev_") for x in questions(own, ["a.jpg"])), "asked only when someone picked it"
    pets = {**EXAMPLE, "views": {**EXAMPLE["views"], crawl: own}}
    got = describe(pets, crawl, "Animal", ["a.jpg"], ask=lambda cfg, files: pest | {"ev_rat": {"noul": 0.8, "answer": "yes", "confidence": 0.8}}
                   if cfg.get("ask_events") == ["rat"] else {}, events=["rat"])
    assert got[3] == {"rat": 0.8}, got
    assert describe(pets, crawl, "Animal", ["a.jpg"], ask=fail, events=["rat"])[3] == {"rat": None}, "unanswered: not a no"
    assert questions(CAMERAS[crawl], ["a.jpg", "b.jpg"])[-1].endswith(" Images are in time order.")

    # The request is what `ask-gemini decide` sent: pictures first, then the scene, one question per key.
    with tempfile.TemporaryDirectory() as d:
        Path(f"{d}/a.jpg").write_bytes(b"\xff\xd8")
        req = decide_request(questions(CAMERAS[garage], [f"{d}/a.jpg"]))
    assert req["model"] == model({}) == "gemini-decision-1", "settings from before they named a model keep theirs"
    assert (model(EXAMPLE), model(EXAMPLE, EXAMPLE["state_checks"])) == ("gemini-decision-2", "gemini-decision-1")
    assert model({"model": "m2"}, {"every": 15}) == model({"model": "m2"}) == "m2"
    assert req["input"] == [{"type": "image", "data": "/9g=", "mime_type": "image/jpeg"},
                            {"type": "text", "text": CAMERAS[garage]["scene"].strip()}]
    assert req["questions"]["person"] == {"type": "noul", "instructions": "Is a person visible in any image?"}
    assert req["questions"]["move"] == {"type": "choice", "instructions": "Over the images, a car in the garage or on its driveway",
                                        "criteria": dict.fromkeys(["gets closer to the camera", "gets farther from the camera",
                                                                   "stays still", "no car there"], "")}

    # each paid call's tokens, by day, for the Describing tab (#46); old days fall off
    with tempfile.TemporaryDirectory() as d:
        for day in ("2026-12-01", "2026-12-01", "2026-12-02"):
            add_usage(f"{d}/u", day, 1500)
        assert json.loads(Path(f"{d}/u").read_text()) == {"2026-12-01": {"calls": 2, "tokens": 3000},
                                                          "2026-12-02": {"calls": 1, "tokens": 1500}}
        for i in range(KEEP_DAYS):
            add_usage(f"{d}/u", f"2027-01-{i + 1:02}", 1)
        kept = json.loads(Path(f"{d}/u").read_text())
        assert len(kept) == KEEP_DAYS and "2026-12-01" not in kept
    print("ok")


if __name__ == "__main__":
    demo()
