# /// script
# requires-python = ">=3.13"
# ///
"""Check where the car rules put each car, on made-up timelines. Free: nothing is contacted.

  uv run custom_components/test_whereabouts.py

Real cases (a household's own history) replay with bin/replay; these show each rule on its own.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "reolink"))  # the module alone: the package needs Home Assistant
from whereabouts import Whereabouts  # noqa: E402

SETTINGS = {
    "places": [
        {"id": "garage", "name": "Garage", "says": "garage", "car": "garage_car",
         "cars": {"Red": "red_in_garage", "Blue": "blue_in_garage"}},
        {"id": "street", "name": "Street", "says": "street", "car": "street_car",
         "cars": {"Red": "red_street", "Blue": "blue_street"}, "hold_after_dark": True},
    ],
    "cars": [{"id": "red", "trip": "input_select.red_trip"}, {"id": "blue", "trip": "input_select.blue_trip"}],
}
MIN = 60


def look(t, place, car=None, anything=None, unsure=False):
    """One camera look at a place: which car it names (or none), and whether any car is there."""
    any_ = "yes" if car or anything else "no"
    out = [{"t": t, "fact": f"{place}_car" if place == "street" else "garage_car", "says": any_}]
    for c in ("red", "blue"):
        f = f"{c}_street" if place == "street" else f"{c}_in_garage"
        out.append({"t": t, "fact": f, "says": "not sure" if unsure and c == car else "yes" if c == car else "no"})
    return out


def run(events, ticks=True):
    wb = Whereabouts(SETTINGS)
    events = sorted(events, key=lambda e: e["t"])
    end = events[-1]["t"] + 1
    if ticks:
        events = sorted(events + [{"t": t, "tick": True} for t in range(0, end, 10 * MIN)], key=lambda e: e["t"])
    for e in events:
        wb.feed(e)
    return wb


def check(name, ok):
    print(("ok  " if ok else "FAIL") + "  " + name)
    return ok


home = {"t": 0, "person": "person.a", "state": "home"}
results = []

wb = run([home, *look(1, "garage", "red")])
results.append(check("a car seen in a spot is there", wb.cars["Red"].state == "Garage"))

wb = run([home, *look(1, "garage", "red"), *look(15 * MIN, "street", "red"), *look(16 * MIN, "garage", "red")])
results.append(check("a lookalike elsewhere doesn't move a car its spot still sees (#364)",
                     wb.cars["Red"].state == "Garage" and wb.spots["street"].state == "Red"))

wb = run([home, *look(1, "street", "blue"),
          {"t": 5 * MIN, "trip": "input_select.blue_trip", "option": "Driving", "by": "person.a"},
          *look(15 * MIN, "street", anything=True),  # someone else's car: a car, not named
          {"t": 20 * MIN, "trip": "input_select.blue_trip", "option": "Parked", "by": "person.a"},
          *look(30 * MIN, "garage", "blue")])
results.append(check("a name a spot only remembers doesn't hold a car there (#49)", wb.cars["Blue"].state == "Garage"))

wb = run([home, *look(1, "garage", "red"), *look(2, "street", "red"), *look(15 * MIN, "street")], ticks=False)
results.append(check("losing sight of a car falls back to another spot still showing it (#364)",
                     wb.cars["Red"].state == "Garage"))

wb = run([home, *look(1, "street", "red"), *look(15 * MIN, "street")])
results.append(check("losing sight of a car with no other spot makes it Unknown", wb.cars["Red"].state == "Unknown"))

wb = Whereabouts(SETTINGS)
wb.feed({"t": 0, "init": {"cars": {"Red": {"state": "Unknown", "seen_by": "camera"}},
                          "spots": {"garage": {"state": "Red", "changed": 0}}, "facts": {"red_in_garage": {"says": "yes", "checked": 0}}}})
wb.feed({"t": 10 * MIN, "tick": True})
results.append(check("a camera's Unknown recovers at the next re-check while a spot shows the car (#364)",
                     wb.cars["Red"].state == "Garage"))

wb = run([{"t": 0, "person": "person.a", "state": "not_home"},
          {"t": 1, "trip": "input_select.red_trip", "option": "Parked", "by": "person.a", "town": "Elsewhere, ST"},
          *look(15 * MIN, "street", "red")])
results.append(check("one sighting at home doesn't undo a trip that parked the car away", wb.cars["Red"].state == "Elsewhere, ST"))

wb = run([{"t": 0, "person": "person.a", "state": "not_home"},
          {"t": 1, "trip": "input_select.red_trip", "option": "Parked", "by": "person.a", "town": "Elsewhere, ST"},
          *look(15 * MIN, "street", "red"), *look(30 * MIN, "street", "red")])
results.append(check("a second look agreeing does undo it", wb.cars["Red"].state == "Street"))

wb = run([{"t": 0, "person": "person.a", "state": "not_home"},
          {"t": 1, "trip": "input_select.red_trip", "option": "Parked", "by": "person.a", "town": "Elsewhere, ST"},
          {"t": 10 * MIN, "person": "person.a", "state": "home"}, *look(15 * MIN, "street", "red")])
results.append(check("so does the trip's person being home", wb.cars["Red"].state == "Street"))

wb = run([home, *look(1, "garage", "red"),
          {"t": 2 * MIN, "trip": "input_select.red_trip", "option": "Parked", "by": "person.a"}])
results.append(check("parking from a phone at home takes the spot holding the car", wb.cars["Red"].state == "Garage"))

wb = run([home, *look(1, "garage", "red"), {"t": 2 * MIN, "trip": "input_select.red_trip", "option": "Driving", "by": "person.a"}])
results.append(check("a trip's Driving outlasts the spot that still shows the car",
                     wb.cars["Red"].state == "Driving" and wb.cars["Red"].driver == "person.a"))

wb = run([home, *look(1, "street", "blue"), {"t": 2, "sun": "below_horizon"}, *look(15 * MIN, "street")])
results.append(check("a spot that holds after dark keeps the car through Empty at night", wb.spots["street"].state == "Blue"))

wb = run([home, *look(1, "garage", "blue"), *look(15 * MIN, "garage", "blue", unsure=True)])
results.append(check("not sure keeps the car named", wb.spots["garage"].state == "Blue" and wb.cars["Blue"].state == "Garage"))

sys.exit(0 if all(results) else 1)
