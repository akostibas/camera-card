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
from whereabouts import Whereabouts, errors  # noqa: E402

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
          {"t": 5 * MIN, "trip": "input_select.blue_trip", "option": "Driving", "by": "person.a", "name": "Ann"},
          *look(15 * MIN, "street", anything=True),  # someone else's car: a car, not named
          {"t": 20 * MIN, "trip": "input_select.blue_trip", "option": "Parked", "by": "person.a", "name": "Ann"},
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
          {"t": 1, "trip": "input_select.red_trip", "option": "Parked", "by": "person.a", "name": "Ann", "town": "Elsewhere, ST", "lat": 1.0, "lon": 2.0},
          *look(15 * MIN, "street", "red")])
results.append(check("one sighting at home doesn't undo a trip that parked the car away", wb.cars["Red"].state == "Elsewhere, ST"))
results.append(check("a trip pins the car where the phone was", (wb.cars["Red"].latitude, wb.cars["Red"].longitude) == (1.0, 2.0)))

wb = run([{"t": 0, "person": "person.a", "state": "not_home"},
          {"t": 1, "trip": "input_select.red_trip", "option": "Parked", "by": "person.a", "name": "Ann", "town": "Elsewhere, ST", "lat": 1.0, "lon": 2.0},
          *look(15 * MIN, "street", "red"), *look(30 * MIN, "street", "red")])
results.append(check("a second look agreeing does undo it", wb.cars["Red"].state == "Street"))

wb = run([{"t": 0, "person": "person.a", "state": "not_home"},
          {"t": 1, "trip": "input_select.red_trip", "option": "Parked", "by": "person.a", "name": "Ann", "town": "Elsewhere, ST", "lat": 1.0, "lon": 2.0},
          {"t": 10 * MIN, "person": "person.a", "state": "home"}, *look(15 * MIN, "street", "red")])
results.append(check("so does the trip's person being home", wb.cars["Red"].state == "Street"))

wb = run([home, *look(1, "garage", "red"),
          {"t": 2 * MIN, "trip": "input_select.red_trip", "option": "Parked", "by": "person.a", "name": "Ann"}])
results.append(check("parking from a phone at home takes the spot holding the car", wb.cars["Red"].state == "Garage"))

wb = run([home, *look(1, "garage", "red"), {"t": 2 * MIN, "trip": "input_select.red_trip", "option": "Driving", "by": "person.a", "name": "Ann"}])
results.append(check("a trip's Driving outlasts the spot that still shows the car",
                     wb.cars["Red"].state == "Driving" and wb.cars["Red"].driver == "Ann" and wb.cars["Red"].event == "Ann drove it away"))

wb = run([home, *look(1, "street", "blue"), {"t": 2, "sun": "below_horizon"}, *look(15 * MIN, "street")])
results.append(check("a spot that holds after dark keeps the car through Empty at night", wb.spots["street"].state == "Blue"))

wb = run([home, *look(1, "garage", "blue"), *look(15 * MIN, "garage", "blue", unsure=True)])
results.append(check("not sure keeps the car named", wb.spots["garage"].state == "Blue" and wb.cars["Blue"].state == "Garage"))

wb = Whereabouts(SETTINGS | {"home": [5.0, 6.0]})
for e in [home, *look(1, "garage", "red")]:
    wb.feed(e)
results.append(check("a car at home is pinned at home", (wb.cars["Red"].latitude, wb.cars["Red"].longitude) == (5.0, 6.0)))

facts = {"garage_car", "red_in_garage", "blue_in_garage", "street_car", "red_street", "blue_street"}
results.append(check("the settings above are fine", errors({"whereabouts": SETTINGS}, facts) == []))
results.append(check("no whereabouts section is fine", errors({}, facts) == []))
bad = {"whereabouts": {"places": [{"id": "garage", "name": "Garage", "says": "garage", "car": "garage_car",
                                   "cars": {"Red": "red_in_garage", "Green": "green_in_garage"}, "colour": 1}],
                       "cars": [{"id": "red", "trip": "switch.red"}, {"id": "Blue Car"}]}}
e = errors(bad, facts)
results.append(check("bad settings say what's wrong", any("Green, which isn't one of the cars" in x for x in e)
                     and any("green_in_garage isn't a fact" in x for x in e) and any("colour isn't a place setting" in x for x in e)
                     and any("trip is the input_select" in x for x in e) and any("Blue Car" in x for x in e)))
results.append(check("a section that isn't places and cars is refused", errors({"whereabouts": []}, facts) != []))

sys.exit(0 if all(results) else 1)
