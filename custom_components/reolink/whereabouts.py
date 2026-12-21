"""Where each car is, from camera facts and phone trips (camera-card#15, #50).

Each parking place becomes a spot: one of the household's cars, "A car" (one it can't name), "Empty" or
"Can't tell"; a car is named in one spot at a time. Each car becomes a location: a place's name,
"Driving", the town a phone parked it in, or "Unknown". `Whereabouts.feed` takes one event at a time, in time order, and returns what changed, so
the same rules serve Home Assistant (`async_whereabouts_sensors`) and a replay of recorded history
(bin/replay). The rules need no Home Assistant; the sensors at the bottom import it.

Settings (`whereabouts` in the settings file; see alerts/example.yaml):
  places: [{id, name, says, car: FACT, cars: {CAR: FACT}, hold_after_dark: bool}]
  cars:   [{id, trip: INPUT_SELECT, picture: URL}]
  trip_hours: 12   how long a car a phone took away can't be seen at home while its driver is away
`car` is the fact "some car is parked here"; `cars` names the fact that says it is that car. A car is
named by its id, capitalised ("leaf" is "Leaf").

Events (dicts with "t", epoch seconds):
  {"fact": NAME, "says": "yes"|"no"|"not sure"}     one fact's answer from a camera look
  {"sun": "above_horizon"|"below_horizon"}
  {"person": ENTITY, "state": "home"|"not_home"|ZONE}
  {"trip": INPUT_SELECT, "option": "Driving"|"Parked", "by": PERSON, "name": "Sam", "town": "City, ST",
   "lat": 0.0, "lon": 0.0}                          a run of a car's trip shortcut, and who ran it
  {"init": {facts, spots, cars, people, sun}}       where things stood when a replay starts
  {"start": true}                                   Home Assistant started: every car re-checks
  {"tick": true}                                    the ten-minute re-check
"""
import re
from dataclasses import asdict, dataclass, field

GONE = ("unknown", "unavailable")
CONFIRM_AFTER = 60  # a look this long after a spot changed is a second look, not the same one
TICK_MINUTES = 10
TRIP_HOURS = 12  # how long a phone that took a car away outranks the camera (#71)


@dataclass
class Car:
    state: str = "unknown"
    since: float | None = None
    seen_by: str = ""
    person: str = ""
    driver: str = ""
    event: str = ""
    latitude: float | None = None
    longitude: float | None = None


@dataclass
class Fact:
    says: str = "unknown"
    checked: float | None = None


@dataclass
class Spot:
    state: str = "unknown"  # what the camera has named here; `shown` is what the spot says
    changed: float | None = None
    maybe: str = ""  # a car one look named here, waiting for a second (#51)
    maybe_at: float | None = None
    seen: str = ""  # this look alone, before a named car is held through it
    shown: str = "unknown"


def car_name(car: dict) -> str:
    return car["id"].capitalize()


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
        self.names = [car_name(c) for c in self.settings["cars"]]
        self.trips = {c["trip"]: car_name(c) for c in self.settings["cars"] if c.get("trip")}
        self.says = {p["name"]: p["says"] for p in self.places}
        self.home = self.settings.get("home")  # [lat, lon], where a car at home is pinned on a map
        self.trip_hours = self.settings.get("trip_hours", TRIP_HOURS)
        for p in self.places:
            self.spots.setdefault(p["id"], Spot())
        for n in self.names:
            self.cars.setdefault(n, Car())

    def fact(self, name):
        return self.facts.get(name, Fact())

    # A spot: the first car whose fact says yes, else whether any car is there. A car is named only once
    # two looks agree (#51): a visitor stopping for a few minutes reads as one of ours to a single look.
    # Until then it's "A car"; a "no" cancels, a "not sure" waits. "A car" and "Can't tell" keep the
    # car last named, and so does "Empty" after dark where `hold_after_dark`. A look older than the spot's
    # last change can't start a sighting: a trip that took the car away let go of its spot (_let_go).
    def _spot(self, p):
        s = self.spots[p["id"]]
        named = next((car for car, f in p["cars"].items() if self.fact(f).says == "yes"), None)
        if named and named != s.state:
            seen = self.fact(p["cars"][named]).checked
            if s.maybe != named and seen is not None and seen >= (s.changed or 0):
                s.maybe, s.maybe_at = named, seen
            if not (seen and s.maybe_at and seen - s.maybe_at > CONFIRM_AFTER):
                named = None
        if named or (s.maybe and self.fact(p["cars"][s.maybe]).says == "no"):
            s.maybe, s.maybe_at = "", None
        any_ = self.fact(p["car"]).says
        now = named or ("A car" if any_ == "yes" or s.maybe else "Empty" if any_ == "no" else "Can't tell")
        s.seen = now
        hold = now in ("A car", "Can't tell") or (p.get("hold_after_dark") and now == "Empty" and self.sun_down)
        old = self.spots[p["id"]].state
        return old if hold and old in self.names else now

    def _held(self, car):
        """The place whose spot names the car, if several: one the camera still sees it in, then the
        latest to name it (#70)."""
        named = [p for p in self.places if self.spots[p["id"]].state == car]
        best = max(named, default=None, key=lambda p: (self.fact(p["cars"][car]).says == "yes", self.spots[p["id"]].changed or 0))
        return best["name"] if best else ""

    def _shown(self, p):
        """A car is in one place (#70): another spot naming it says what its camera sees instead."""
        s = self.spots[p["id"]]
        if s.state not in self.names or self.cars[s.state].state == p["name"]:
            return s.state
        return "A car" if s.seen in self.names or not s.seen else s.seen

    def _publish(self):
        out = []
        for p in self.places:
            s = self.spots[p["id"]]
            if (now := self._shown(p)) != s.shown:
                s.shown = now
                out.append(("spot", p["id"], now))
        return out

    def _kept(self, car, was):
        """The place the car is in still sees it: another spot's sighting is a lookalike (#364). Seeing,
        not just showing: a spot keeps a car's name through "A car", even after it drove off."""
        return any(p["name"] == was and self.spots[p["id"]].state == car and self.fact(p["cars"][car]).says == "yes"
                   for p in self.places)

    def _taken(self, car, t):
        """A phone took the car away and its driver isn't home yet: a camera sighting at home is a
        lookalike, until the trip is `trip_hours` old (#71)."""
        c = self.cars[car]
        return (c.seen_by == "trip" and c.state not in self.says and c.since is not None
                and t - c.since < self.trip_hours * 3600 and self.people.get(c.person, {}).get("state") != "home")

    def _confirmed(self, car):
        """A later look still says yes for the spot holding the car: two looks agree."""
        for p in self.places:
            s, f = self.spots[p["id"]], self.fact(p["cars"][car])
            if s.state == car and f.says == "yes" and f.checked and s.changed and f.checked - s.changed > CONFIRM_AFTER:
                return True
        return False

    def _move(self, car, t, trig, spot_change=None, trip=None):
        """The car's new place for one trigger, or None."""
        c = self.cars[car]
        was = c.state
        held = self._held(car)
        away = c.seen_by == "trip" and was not in self.says
        if trig == "camera":
            place, old, new = spot_change
            if old in GONE or new in GONE:
                return None
            # The spot named it only once two looks agreed (#51), so this is no lone lookalike sighting.
            if new == car and was != place and not self._kept(car, was) and not self._taken(car, t):
                return place
            if old == car and new != car and was == place:
                return held or "Unknown"
            return None
        if trig == "trip":
            if trip["option"] == "Driving":
                return "Driving"
            if self.people.get(trip.get("by"), {}).get("state") == "home" and held:
                return held
            return trip.get("town") or "Unknown"
        if held and (was in GONE or (was == "Unknown" and c.seen_by == "camera") or (away and self._confirmed(car) and not self._taken(car, t))):
            return held
        return None

    def _set(self, car, place, t, trig, trip=None, spot=None):
        c = self.cars[car]
        name = (trip or {}).get("name") or "Someone"
        c.state, c.since = place, t
        c.seen_by = "trip" if trig == "trip" else "camera"
        c.person = (trip or {}).get("by", "") if trig == "trip" else ""
        c.driver = name if place == "Driving" else ""
        if trig == "trip":
            c.latitude, c.longitude = trip.get("lat"), trip.get("lon")
        elif place in self.says and self.home:
            c.latitude, c.longitude = self.home
        else:
            c.latitude = c.longitude = None
        if trig == "trip" and place in self.says:
            c.event = f"{name} parked it at home: {self.says[place]}"
        elif trig == "trip":
            c.event = f"{name} drove it away" if place == "Driving" else f"{name} parked it in {trip.get('town') or 'an unknown place'}"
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

    def _let_go(self, car, t):
        """A trip took the car away: spots stop naming it until two later looks agree it's back (a look
        taken as it pulled out, or held through "not sure", would otherwise put it straight back)."""
        if self.cars[car].state in self.says:
            return []
        out = []
        for p in self.places:
            s = self.spots[p["id"]]
            if s.state == car:
                s.state, s.changed, s.maybe, s.maybe_at = "", t, "", None
                s.state = self._spot(p)
                out.append(("spot", p["id"], s.state))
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
        """Apply one event; returns the changes it caused: ("spot", id, shown) and (car, place, event)."""
        out = [c for c in self._feed(e) if c[0] != "spot"]
        return out + self._publish()

    def _feed(self, e):
        t = e["t"]
        if "init" in e:
            i = e["init"]
            for k, v in i.get("facts", {}).items():
                self.facts[k] = Fact(**v)
            for k, v in i.get("spots", {}).items():
                self.spots[k] = Spot(**v)
                self.spots[k].shown = self.spots[k].state
            for k, v in i.get("cars", {}).items():
                self.cars[k] = Car(**{f: x for f, x in v.items() if f in Car.__dataclass_fields__})
            self.people |= {k: {"state": v} for k, v in i.get("people", {}).items()}
            if i.get("sun"):
                self.sun_down = i["sun"] == "below_horizon"
            return []
        if "fact" in e:
            f = self.facts.setdefault(e["fact"], Fact())
            f.says, f.checked = e["says"], t
            # A fact's look reaches the cars before the spot it changes, as the household templates did.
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
                    out.append(self._set(name, self._move(name, t, "trip", trip=e), t, "trip", trip=e))
                    out += self._let_go(name, t)
                elif car:
                    p = self._move(name, t, "other")
                    if p:
                        out.append(self._set(name, p, t, "other"))
            return out
        if "start" in e or "tick" in e:
            return self._respot(t) + self._recheck(t, "seed")
        raise ValueError(f"unknown event {e!r}")


SLUG = re.compile(r"^[a-z][a-z0-9_]*$")


def errors(settings: dict, facts: set | None = None) -> list[str]:
    """What's wrong with the `whereabouts` section, in words for the admin. facts: the facts views keep."""
    w = (settings or {}).get("whereabouts")
    if w is None:
        return []
    if not isinstance(w, dict) or not isinstance(w.get("places"), list) or not isinstance(w.get("cars"), list):
        return ["whereabouts: needs places: and cars:, each a list"]
    out, names = [], []
    for c in w["cars"]:
        if not isinstance(c, dict) or not SLUG.match(str(c.get("id", ""))):
            out.append(f"whereabouts: a car's id is lowercase letters, digits and _, like leaf, not {c!r}")
            continue
        names.append(car_name(c))
        if c.get("trip") is not None and not str(c["trip"]).startswith("input_select."):
            out.append(f"whereabouts: {c['id']}: trip is the input_select its shortcut sets, not {c['trip']}")
        out += [f"whereabouts: {c['id']}: {k} isn't a car setting (id, trip, picture)" for k in c if k not in ("id", "trip", "picture")]
    seen = set()
    for p in w["places"]:
        if not isinstance(p, dict) or not SLUG.match(str(p.get("id", ""))):
            out.append(f"whereabouts: a place's id is lowercase letters, digits and _, like garage, not {p!r}")
            continue
        k = p["id"]
        out += [f"whereabouts: {k}: needs {x}" for x in ("name", "says", "car", "cars") if not p.get(x)]
        out += [f"whereabouts: {k}: {x} isn't a place setting (id, name, says, car, cars, hold_after_dark)"
                for x in p if x not in ("id", "name", "says", "car", "cars", "hold_after_dark")]
        if isinstance(p.get("cars"), dict):
            out += [f"whereabouts: {k}: cars names {x}, which isn't one of the cars" for x in p["cars"] if x not in names]
            out += [f"whereabouts: {k}: cars has no fact for {x}" for x in names if x not in p["cars"]]
        if facts is not None:
            used = [p.get("car")] + list((p.get("cars") or {}).values() if isinstance(p.get("cars"), dict) else [])
            out += [f"whereabouts: {k}: {f} isn't a fact any view keeps" for f in used if f and f not in facts]
        if k in seen:
            out.append(f"whereabouts: {k} is listed twice")
        seen.add(k)
    th = w.get("trip_hours", TRIP_HOURS)
    if isinstance(th, bool) or not isinstance(th, (int, float)) or th <= 0:
        out.append(f"whereabouts: trip_hours is a number of hours, like 12, not {th!r}")
    if len(set(names)) != len(names):
        out.append("whereabouts: a car is listed twice")
    return out


def _iso(t):
    from homeassistant.util import dt as dt_util

    return dt_util.as_local(dt_util.utc_from_timestamp(t)).isoformat() if t else None


async def async_whereabouts_sensors(hass, config_entry, settings: dict, facts: set) -> list:
    """A sensor per spot (sensor.<id>_spot) and per car (sensor.<id>), kept by the rules above."""
    import logging

    from homeassistant.components.sensor import SensorEntity
    from homeassistant.const import EVENT_CALL_SERVICE
    from homeassistant.core import callback
    from homeassistant.helpers import entity_registry as er
    from homeassistant.helpers.event import async_track_state_change_event, async_track_time_change
    from homeassistant.helpers.restore_state import RestoreEntity
    from homeassistant.helpers.start import async_at_started
    from homeassistant.util import dt as dt_util

    log = logging.getLogger(__name__)
    if (bad := errors(settings, facts)) or not settings.get("whereabouts"):
        for e in bad:
            log.error("camera_alerts.yaml: %s", e)
        return []
    w = dict(settings["whereabouts"])
    host_id = config_entry.runtime_data.host.unique_id
    pictures = {car_name(c): c.get("picture") for c in w["cars"]}

    # COMPAT: remove after 2027-01-06. These names were the household's template sensors before #50;
    # their registry entries would push ours to sensor.leaf_2.
    reg = er.async_get(hass)
    wanted = [f"sensor.{p['id']}_spot" for p in w["places"]] + [f"sensor.{c['id']}" for c in w["cars"]]
    for eid in wanted:
        if (old := reg.async_get(eid)) and old.platform == "template":
            log.warning("whereabouts: taking %s over from a template sensor", eid)
            reg.async_remove(eid)

    class Keeper:
        """Feeds the rules from Home Assistant once every sensor has restored its last state."""

        def __init__(self) -> None:
            self.wb: Whereabouts | None = None
            self.entities: list = []
            self.restored: dict = {"spots": {}, "cars": {}}
            self.waiting = 0

        def ready(self) -> None:
            self.waiting -= 1
            if self.waiting:
                return
            zone = hass.states.get("zone.home")
            home = [zone.attributes.get("latitude"), zone.attributes.get("longitude")] if zone else None
            self.wb = Whereabouts(w | {"home": home})
            sun = hass.states.get("sun.sun")
            fstates = {f: hass.states.get(f"sensor.{f}") for f in facts}
            self.wb.feed({"t": dt_util.utcnow().timestamp(), "init": {
                "facts": {f: {"says": s.state, "checked": _ts(s.attributes.get("checked"))} for f, s in fstates.items() if s},
                "people": {s.entity_id: s.state for s in hass.states.async_all("person")},
                "sun": sun.state if sun else None, **self.restored}})
            ids = [f"sensor.{f}" for f in facts]
            config_entry.async_on_unload(async_track_state_change_event(hass, ids, self._fact))
            config_entry.async_on_unload(async_track_state_change_event(hass, ["sun.sun"], self._sun))
            config_entry.async_on_unload(async_track_state_change_event(
                hass, [s.entity_id for s in hass.states.async_all("person")], self._person))
            config_entry.async_on_unload(hass.bus.async_listen(EVENT_CALL_SERVICE, self._call))
            config_entry.async_on_unload(async_track_time_change(
                hass, self._tick, minute=list(range(0, 60, TICK_MINUTES)), second=0))
            for ent in self.entities:  # the restored values: feeding writes only what changes
                ent.async_write_ha_state()
            # not bus.async_listen_once: unloading after it fired logs "Unable to remove unknown job listener" (#62)
            config_entry.async_on_unload(async_at_started(hass, self._started))

        @callback
        def _started(self, _hass) -> None:
            self.feed({"start": True})

        @callback
        def feed(self, e: dict) -> None:
            if self.wb is None:
                return
            try:
                changed = self.wb.feed({"t": dt_util.utcnow().timestamp()} | e)
            except Exception:  # noqa: BLE001 - one bad event mustn't stop the rest
                log.exception("whereabouts: %s", e)
                return
            if changed:
                for ent in self.entities:
                    ent.async_write_ha_state()

        @callback
        def _fact(self, event) -> None:
            new, old = event.data["new_state"], event.data["old_state"]
            if new is None or new.state in GONE:
                return
            # A look writes the fact even when its answer is the same: `checked` moves.
            if old is not None and old.state == new.state and old.attributes.get("checked") == new.attributes.get("checked"):
                return
            self.feed({"fact": new.entity_id.removeprefix("sensor."), "says": new.state})

        @callback
        def _sun(self, event) -> None:
            new, old = event.data["new_state"], event.data["old_state"]
            if new is not None and (old is None or old.state != new.state):
                self.feed({"sun": new.state})

        @callback
        def _person(self, event) -> None:
            new = event.data["new_state"]
            if new is not None:
                self.feed({"person": new.entity_id, "state": new.state})

        @callback
        def _call(self, event) -> None:
            d = event.data
            if d.get("domain") != "input_select" or d.get("service") != "select_option":
                return
            sd = d.get("service_data") or {}
            ents = sd.get("entity_id") or []
            ents = [ents] if isinstance(ents, str) else list(ents)
            trip = next((x for x in ents if x in self.wb.trips), None) if self.wb else None
            uid = event.context.user_id
            who = next((s for s in hass.states.async_all("person") if uid and s.attributes.get("user_id") == uid), None)
            e = {"trip": trip or (ents[0] if ents else "input_select.?"), "option": sd.get("option", "")}
            if who:
                src = (who.attributes.get("source") or "").replace("device_tracker.", "sensor.") + "_geocoded_location"
                g = hass.states.get(src)
                town = ", ".join(x for x in ((g.attributes.get("Locality"), g.attributes.get("Administrative Area")) if g else ()) if x)
                e |= {"by": who.entity_id, "name": who.name, "town": town,
                      "lat": who.attributes.get("latitude"), "lon": who.attributes.get("longitude")}
            self.feed(e)

        @callback
        def _tick(self, _now) -> None:
            self.feed({"tick": True})

    keeper = Keeper()

    class Base(SensorEntity, RestoreEntity):
        _attr_should_poll = False

        async def async_added_to_hass(self) -> None:
            await super().async_added_to_hass()
            old = await self.async_get_last_state()
            if old is None or old.state in GONE:
                old = _orphaned(self.entity_id)
            if old is not None and old.state not in GONE:
                self.restore(old)
            keeper.ready()

    def _orphaned(entity_id: str):
        """COMPAT: remove after 2027-01-06. The last state saved under a registry entry that's gone: Home
        Assistant only restores to the entry that saved it, and the takeover above made new entries."""
        from homeassistant.helpers.restore_state import async_get as restore_data

        found = [s for rid, s in restore_data(hass).last_states_by_entity_registry_id.items()
                 if s.state.entity_id == entity_id and reg.entities.get_entry(rid) is None]
        return max(found, key=lambda s: s.last_seen).state if found else None

    class SpotSensor(Base):
        def __init__(self, p: dict) -> None:
            self._id = p["id"]
            self._attr_unique_id = f"{host_id}_spot_{p['id']}"
            self._attr_name = f"{p['id'].replace('_', ' ').capitalize()} spot"
            self.entity_id = f"sensor.{p['id']}_spot"

        def restore(self, old) -> None:
            keeper.restored["spots"][self._id] = {"state": old.state, "changed": old.last_changed.timestamp(),
                                                  "maybe": old.attributes.get("maybe", ""),
                                                  "maybe_at": _ts(old.attributes.get("maybe_seen"))}

        @property
        def _spot(self) -> Spot | None:
            return keeper.wb.spots.get(self._id) if keeper.wb else None

        @property
        def native_value(self):
            return self._spot.shown if self._spot and self._spot.shown not in GONE else None

        @property
        def icon(self):
            return "mdi:parking" if self.native_value in (None, "Empty", "Can't tell") else "mdi:car"

        @property
        def entity_picture(self):
            return pictures.get(self.native_value)

        @property
        def extra_state_attributes(self):
            s = self._spot
            return {"maybe": s.maybe, "maybe_seen": _iso(s.maybe_at)} if s and s.maybe else {}

    class CarSensor(Base):
        _attr_icon = "mdi:car-electric"

        def __init__(self, c: dict) -> None:
            self._name = car_name(c)
            self._attr_unique_id = f"{host_id}_car_{c['id']}"
            self._attr_name = self._name
            self.entity_id = f"sensor.{c['id']}"
            self._attr_entity_picture = c.get("picture")

        def restore(self, old) -> None:
            a = old.attributes
            keeper.restored["cars"][self._name] = {
                "state": old.state, "since": _ts(a.get("since")), "seen_by": a.get("seen_by", ""),
                "person": a.get("person", ""), "driver": a.get("driver", ""), "event": a.get("event", ""),
                "latitude": a.get("latitude"), "longitude": a.get("longitude")}

        @property
        def _car(self) -> Car | None:
            return keeper.wb.cars.get(self._name) if keeper.wb else None

        @property
        def native_value(self):
            return self._car.state if self._car and self._car.state not in GONE else None

        @property
        def extra_state_attributes(self):
            if not self._car:
                return {}
            a = asdict(self._car)
            a.pop("state")
            a["since"] = _iso(a["since"])
            return a

    keeper.entities = [SpotSensor(p) for p in w["places"]] + [CarSensor(c) for c in w["cars"]]
    keeper.waiting = len(keeper.entities)
    return keeper.entities


def _ts(iso):
    from homeassistant.util import dt as dt_util

    if not iso:
        return None
    d = dt_util.parse_datetime(str(iso))
    return d.timestamp() if d else None
