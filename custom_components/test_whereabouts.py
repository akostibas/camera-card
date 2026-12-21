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
away = {"t": 0, "person": "person.a", "state": "not_home"}
T = 15 * MIN  # between scheduled looks


def seen(t, place, car):
    """A car parked: two looks agree."""
    return look(t, place, car) + look(t + T, place, car)


def trip(t, car, option, **kw):
    return {"t": t, "trip": f"input_select.{car}_trip", "option": option, "by": "person.a", "name": "Ann"} | kw


results = []

wb = run([home, *seen(1, "garage", "red")])
results.append(check("a car two looks agree on is there", wb.cars["Red"].state == "Garage" and wb.spots["garage"].state == "Red"))

wb = run([home, *look(1, "garage", "red")])
results.append(check("one look names no car: the spot says a car is there (#51)",
                     wb.spots["garage"].state == "A car" and wb.cars["Red"].state == "unknown"))

wb = run([home, *seen(1, "garage", "red"), *look(2 * T, "street", "red"), *look(3 * T, "street")])
results.append(check("a visitor caught by one look never becomes our car (#51)",
                     wb.cars["Red"].state == "Garage" and wb.spots["street"].state == "Empty" and not wb.spots["street"].maybe))

wb = run([home, *look(1, "street", "blue"), *look(T, "street", "blue", unsure=True)])
pending = wb.spots["street"].state == "A car" and wb.spots["street"].maybe == "Blue"
for e in look(2 * T, "street", "blue"):
    wb.feed(e)
results.append(check("not sure neither confirms nor cancels: the next yes names it (#51)",
                     pending and wb.spots["street"].state == "Blue" and wb.cars["Blue"].state == "Street"))

wb = run([home, *seen(1, "garage", "red"), *seen(2 * T, "street", "red"), *look(3 * T + MIN, "garage", "red")])
results.append(check("a lookalike elsewhere doesn't move a car its spot still sees (#364)", wb.cars["Red"].state == "Garage"))
results.append(check("a car is in one place: the lookalike's spot says a car is there (#70)",
                     wb.spots["garage"].shown == "Red" and wb.spots["street"].shown == "A car"))

# Three spots name Red; when its own spot loses it, one still seeing it beats a later name held in the dark,
# and comes after it in the list: certainty over recency (#70).
THREE = {"places": SETTINGS["places"][:1] + [{"id": "drive", "name": "Drive", "says": "drive", "car": "drive_car",
                                              "cars": {"Red": "red_drive", "Blue": "blue_drive"}, "hold_after_dark": True}]
                   + SETTINGS["places"][1:],
         "cars": SETTINGS["cars"]}
wb = Whereabouts(THREE)
wb.feed({"t": 0, "init": {"cars": {"Red": {"state": "Garage", "seen_by": "camera"}}, "sun": "below_horizon",
                          "spots": {"garage": {"state": "Red", "changed": 0}, "street": {"state": "Red", "changed": 100},
                                    "drive": {"state": "Red", "changed": 200}},
                          "facts": {"red_in_garage": {"says": "yes", "checked": 300}, "red_street": {"says": "yes", "checked": 300},
                                    "red_drive": {"says": "no", "checked": 300}, "drive_car": {"says": "no", "checked": 300}}}})
for f in ("garage_car", "red_in_garage"):
    wb.feed({"t": 400, "fact": f, "says": "no"})
results.append(check("losing a car goes to the spot that still sees it before a later one that can't (#70)",
                     wb.cars["Red"].state == "Street" and wb.spots["street"].shown == "Red" and wb.spots["drive"].shown == "Empty"))

wb = run([home, *seen(1, "street", "blue"), trip(T + 5 * MIN, "blue", "Driving"),
          *look(2 * T, "street", anything=True),  # someone else's car: a car, not named
          trip(2 * T + 5 * MIN, "blue", "Parked"), *seen(3 * T, "garage", "blue")])
results.append(check("a name a spot only remembers doesn't hold a car there (#49)", wb.cars["Blue"].state == "Garage"))

wb = run([home, *seen(1, "garage", "red"), *seen(2, "street", "red"), *look(2 * T, "street")], ticks=False)
results.append(check("losing sight of a car falls back to another spot still showing it (#364)",
                     wb.cars["Red"].state == "Garage"))

wb = run([home, *seen(1, "street", "red"), *look(2 * T, "street")])
results.append(check("losing sight of a car with no other spot makes it Unknown", wb.cars["Red"].state == "Unknown"))

wb = Whereabouts(SETTINGS)
wb.feed({"t": 0, "init": {"cars": {"Red": {"state": "Unknown", "seen_by": "camera"}},
                          "spots": {"garage": {"state": "Red", "changed": 0}}, "facts": {"red_in_garage": {"says": "yes", "checked": 0}}}})
wb.feed({"t": 10 * MIN, "tick": True})
results.append(check("a camera's Unknown recovers at the next re-check while a spot shows the car (#364)",
                     wb.cars["Red"].state == "Garage"))

parked_away = trip(1, "red", "Parked", town="Elsewhere, ST", lat=1.0, lon=2.0)
wb = run([away, parked_away, *look(T, "street", "red")])
results.append(check("one sighting at home doesn't undo a trip that parked the car away", wb.cars["Red"].state == "Elsewhere, ST"))
results.append(check("a trip pins the car where the phone was", (wb.cars["Red"].latitude, wb.cars["Red"].longitude) == (1.0, 2.0)))

wb = run([away, parked_away, *seen(T, "street", "red")])
results.append(check("nor do two, while the driver is still away: a lookalike (#71)",
                     wb.cars["Red"].state == "Elsewhere, ST" and wb.spots["street"].shown == "A car"))

wb = run([away, parked_away, *seen(T, "street", "red"), {"t": 3 * T, "person": "person.a", "state": "home"},
          *look(4 * T, "street", "red")])
results.append(check("once the driver is home, the camera brings the car home (#71)", wb.cars["Red"].state == "Street"))

H = 3600
wb = run([away, parked_away, *seen(11 * H, "street", "red"), *seen(12 * H + T, "street", "red")])
results.append(check("after trip_hours, the camera outranks the phone again (#71)", wb.cars["Red"].state == "Street"))

wb = run([away, trip(1, "red", "Driving"), *seen(T, "street", "red")])
results.append(check("a car being driven isn't seen at home while its driver is away (#71)", wb.cars["Red"].state == "Driving"))

wb = run([home, *seen(1, "garage", "red"), trip(2 * T, "red", "Driving"), *look(3 * T, "garage", "red", unsure=True),
          *look(4 * T, "garage", "red")])
one = wb.cars["Red"].state
for e in look(5 * T, "garage", "red"):
    wb.feed(e)
results.append(check("a car back in a spot that never stopped showing it comes home once two later looks agree",
                     one == "Driving" and wb.cars["Red"].state == "Garage"))

wb = run([home, *seen(1, "garage", "red"), *look(2 * T, "garage", "red", unsure=True), trip(2 * T + MIN, "red", "Driving"),
          *look(2 * T + 2 * MIN, "garage", "red", unsure=True), *look(2 * T + 3 * MIN, "street", "red")])
results.append(check("a car pulling out stays Driving: its spot let go of it, whatever the looks catch as it goes",
                     wb.cars["Red"].state == "Driving" and wb.spots["garage"].state == "A car"))

wb = run([home, *seen(1, "garage", "red"), trip(2 * T, "red", "Parked")])
results.append(check("parking from a phone at home takes the spot holding the car", wb.cars["Red"].state == "Garage"))

wb = run([home, *seen(1, "garage", "red"), trip(2 * T, "red", "Driving")], ticks=False)
results.append(check("a trip's Driving outlasts the spot that still shows the car",
                     wb.cars["Red"].state == "Driving" and wb.cars["Red"].driver == "Ann" and wb.cars["Red"].event == "Ann drove it away"))

wb = run([home, *seen(1, "street", "blue"), {"t": T + 2, "sun": "below_horizon"}, *look(2 * T, "street")])
results.append(check("a spot that holds after dark keeps the car through Empty at night", wb.spots["street"].state == "Blue"))

wb = run([home, *seen(1, "garage", "blue"), *look(2 * T, "garage", "blue", unsure=True)])
results.append(check("not sure keeps a named car named", wb.spots["garage"].state == "Blue" and wb.cars["Blue"].state == "Garage"))

wb = Whereabouts(SETTINGS | {"home": [5.0, 6.0]})
for e in [home, *seen(1, "garage", "red")]:
    wb.feed(e)
results.append(check("a car at home is pinned at home", (wb.cars["Red"].latitude, wb.cars["Red"].longitude) == (5.0, 6.0)))

facts = {"garage_car", "red_in_garage", "blue_in_garage", "street_car", "red_street", "blue_street"}
results.append(check("the settings above are fine", errors({"whereabouts": SETTINGS}, facts) == []))
results.append(check("no whereabouts section is fine", errors({}, facts) == []))
results.append(check("trip_hours must be a number of hours",
                     any("trip_hours" in x for x in errors({"whereabouts": SETTINGS | {"trip_hours": "half a day"}}, facts))))
bad = {"whereabouts": {"places": [{"id": "garage", "name": "Garage", "says": "garage", "car": "garage_car",
                                   "cars": {"Red": "red_in_garage", "Green": "green_in_garage"}, "colour": 1}],
                       "cars": [{"id": "red", "trip": "switch.red"}, {"id": "Blue Car"}]}}
e = errors(bad, facts)
results.append(check("bad settings say what's wrong", any("Green, which isn't one of the cars" in x for x in e)
                     and any("green_in_garage isn't a fact" in x for x in e) and any("colour isn't a place setting" in x for x in e)
                     and any("trip is the input_select" in x for x in e) and any("Blue Car" in x for x in e)))
results.append(check("a section that isn't places and cars is refused", errors({"whereabouts": []}, facts) != []))

sys.exit(0 if all(results) else 1)
