"""Where each car is, from camera facts and phone trips (camera-card#15). No Home Assistant needed.

Each parking place becomes a spot: one of the household's cars, "A car" (one it can't name), "Empty" or
"Can't tell". Each car becomes a location: a place's name, "Driving", the town a phone parked it in, or
"Unknown". `Whereabouts.feed` takes one event at a time, in time order, and returns what changed, so
the same rules serve Home Assistant and a replay of recorded history (bin/replay).

Settings (`whereabouts` in the settings file):
  places: [{id, name, says, car: FACT, cars: {CAR: FACT}, hold_after_dark: bool}]
  cars:   [{id, trip: INPUT_SELECT}]
`car` is the fact "some car is parked here"; `cars` names the fact that says it is that car.

Events (dicts with "t", epoch seconds):
  {"fact": NAME, "says": "yes"|"no"|"not sure"}     one fact's answer from a camera look
  {"sun": "above_horizon"|"below_horizon"}
  {"person": ENTITY, "state": "home"|"not_home"|ZONE, "lat", "lon"}
  {"trip": INPUT_SELECT, "option": "Driving"|"Parked", "by": PERSON, "town": "City, ST"}
  {"init": {facts, spots, cars, people, sun}}       where things stood when a replay starts
  {"start": true}                                   Home Assistant started: every car re-checks
  {"tick": true}                                    the ten-minute re-check
"""
from dataclasses import dataclass, field

GONE = ("unknown", "unavailable")
CONFIRM_AFTER = 60  # a look this long after a spot changed is a second look, not the same one


@dataclass
class Car:
    state: str = "unknown"
    since: float | None = None
    seen_by: str = ""
    person: str = ""
    driver: str = ""
    event: str = ""


@dataclass
class Fact:
    says: str = "unknown"
    checked: float | None = None


@dataclass
class Spot:
    state: str = "unknown"
    changed: float | None = None


@dataclass
class Whereabouts:
    settings: dict
    facts: dict = field(default_factory=dict)
    spots: dict = field(default_factory=dict)
    cars: dict = field(default_factory=dict)
    people: dict = field(default_factory=dict)
    sun_down: bool = False

    def __post_init__(self):
        self.places = self.settings["places"]
        self.names = [c["id"].capitalize() for c in self.settings["cars"]]
        self.trips = {c["trip"]: c["id"].capitalize() for c in self.settings["cars"] if c.get("trip")}
        self.says = {p["name"]: p["says"] for p in self.places}
        for p in self.places:
            self.spots.setdefault(p["id"], Spot())
        for n in self.names:
            self.cars.setdefault(n, Car())

    def fact(self, name):
        return self.facts.get(name, Fact())

    # A spot: the first car whose fact says yes, else whether any car is there. "A car" and "Can't tell"
    # keep the car last named, and so does "Empty" after dark where `hold_after_dark`.
    def _spot(self, p):
        named = next((car for car, f in p["cars"].items() if self.fact(f).says == "yes"), None)
        any_ = self.fact(p["car"]).says
        now = named or ("A car" if any_ == "yes" else "Empty" if any_ == "no" else "Can't tell")
        hold = now in ("A car", "Can't tell") or (p.get("hold_after_dark") and now == "Empty" and self.sun_down)
        old = self.spots[p["id"]].state
        return old if hold and old in self.names else now

    def _held(self, car):
        """The first place whose spot names the car."""
        return next((p["name"] for p in self.places if self.spots[p["id"]].state == car), "")

    def _kept(self, car, was):
        """The place the car is in still sees it: another spot's sighting is a lookalike (#364). Seeing,
        not just showing: a spot keeps a car's name through "A car", even after it drove off."""
        return any(p["name"] == was and self.spots[p["id"]].state == car and self.fact(p["cars"][car]).says == "yes"
                   for p in self.places)

    def _confirmed(self, car):
        """A later look still says yes for the spot holding the car: two looks agree."""
        for p in self.places:
            s, f = self.spots[p["id"]], self.fact(p["cars"][car])
            if s.state == car and f.says == "yes" and f.checked and s.changed and f.checked - s.changed > CONFIRM_AFTER:
                return True
        return False

    def _move(self, car, t, trig, spot_change=None, trip=None):
        """The car's new place for one trigger, or None. Mirrors the household template's `place`."""
        c = self.cars[car]
        was = c.state
        held = self._held(car)
        away = c.seen_by == "trip" and was not in self.says
        vouched = self.people.get(c.person, {}).get("state") == "home"
        if trig == "camera":
            place, old, new = spot_change
            if old in GONE or new in GONE:
                return None
            if new == car and was != place and not self._kept(car, was) and (not away or vouched):
                return place
            if old == car and new != car and was == place:
                return held or "Unknown"
            return None
        if trig == "trip":
            if trip["option"] == "Driving":
                return "Driving"
            if self.people.get(trip["by"], {}).get("state") == "home" and held:
                return held
            return trip.get("town") or "Unknown"
        if held and (was in GONE or (was == "Unknown" and c.seen_by == "camera") or (away and (vouched or self._confirmed(car)))):
            return held
        return None

    def _set(self, car, place, t, trig, trip=None, spot=None):
        c = self.cars[car]
        by = trip and trip["by"]
        c.state, c.since = place, t
        c.seen_by = "trip" if trig == "trip" else "camera"
        c.person = by if trig == "trip" else ""
        c.driver = by if place == "Driving" else ""
        if trig == "trip" and place in self.says:
            c.event = f"{by} parked it at home: {self.says[place]}"
        elif trig == "trip":
            c.event = f"{by} drove it away" if place == "Driving" else f"{by} parked it in {trip.get('town') or 'an unknown place'}"
        elif place in self.says:
            c.event = f"Parked at home: {self.says[place]} (seen by camera)"
        else:
            c.event = f"No longer seen at home ({self.says.get(spot, spot)})"
        return (car, place, c.event)

    def _recheck(self, t, trig):
        out = []
        for car in self.names:
            p = self._move(car, t, trig)
            if p:
                out.append(self._set(car, p, t, trig))
        return out

    def _respot(self, t):
        """Re-render every spot; each change is a camera trigger for every car."""
        out = []
        for p in self.places:
            s = self.spots[p["id"]]
            new = self._spot(p)
            if new != s.state:
                old, s.state, s.changed = s.state, new, t
                out.append(("spot", p["id"], new))
                for car in self.names:
                    place = self._move(car, t, "camera", (p["name"], old, new))
                    if place:
                        out.append(self._set(car, place, t, "camera", spot=p["name"]))
        return out

    def feed(self, e):
        """Apply one event; returns the changes it caused: ("spot", id, state) and (car, place, event)."""
        t = e["t"]
        if "init" in e:
            i = e["init"]
            for k, v in i.get("facts", {}).items():
                self.facts[k] = Fact(**v)
            for k, v in i.get("spots", {}).items():
                self.spots[k] = Spot(**v)
            for k, v in i.get("cars", {}).items():
                self.cars[k] = Car(**v)
            self.people |= {k: {"state": v} for k, v in i.get("people", {}).items()}
            self.sun_down = i.get("sun") == "below_horizon"
            return []
        if "fact" in e:
            f = self.facts.setdefault(e["fact"], Fact())
            f.says, f.checked = e["says"], t
            # A fact's look reaches the cars before the spot it changes (template render is async).
            out = []
            if any(e["fact"] in p["cars"].values() for p in self.places):
                out += self._recheck(t, "look")
            return out + self._respot(t)
        if "sun" in e:
            self.sun_down = e["sun"] == "below_horizon"
            return self._respot(t)
        if "person" in e:
            self.people[e["person"]] = {"state": e["state"]}
            return []
        if "trip" in e:
            car = self.trips.get(e["trip"])
            out = [] if car else self._recheck(t, "other")
            for name in self.names:
                if name == car:
                    p = self._move(name, t, "trip", trip=e)
                    out.append(self._set(name, p, t, "trip", trip=e))
                elif car:
                    p = self._move(name, t, "other")
                    if p:
                        out.append(self._set(name, p, t, "other"))
            return out
        if "start" in e or "tick" in e:
            return self._respot(t) + self._recheck(t, "seed")
        raise ValueError(f"unknown event {e!r}")
