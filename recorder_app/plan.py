"""Measurement scenarios of the proposal, adapted to 2 cars + 1 motorcycle.

A recording is described by a flat `conditions` dict. `plan_key` reduces it to the
fields that identify a planned item, so finished recordings tick off the plan.
"""

from __future__ import annotations

import math
from itertools import combinations

VEHICLES = {"car1": "Car 1", "car2": "Car 2", "moto": "Motorcycle"}
# "rev" only occurs in recordings made before 2000 and 3000 rpm were separated.
ENGINES = {"idle": "Idle", "2000rpm": "2000 rpm", "3000rpm": "3000 rpm", "revved": "Revved, rpm unknown",
           "rev": "2000–3000 rpm"}
REPEATS = 3


def engine_options(*vehicles: str) -> list[str]:
    """The motorcycle shows no rpm, so it has no rpm settings."""
    return ["idle", "revved"] if "moto" in vehicles else ["idle", "2000rpm", "3000rpm"]


def planned_engines(vehicle: str) -> list[str]:
    return ["idle"] if vehicle == "moto" else engine_options(vehicle)


SIDES = {"front": "Front", "left": "Left side", "rear": "Rear", "right": "Right side", "": "Not noted"}

SCENARIOS = {
    "static": "Static, 8 angles",
    "circular": "Circle around the array",
    "passby": "Straight pass-by",
    "two": "Two vehicles together",
    "distance": "Two-array distance test",
    "ambient": "Ambient noise",
    "free": "Free / pilot test",
}
# Seconds of measurement; 0 = until "Finish" is pressed.
DURATION = {"static": 20, "circular": 0, "passby": 0, "two": 20, "distance": 20, "ambient": 60, "free": 0}
# Distance between the arrays in metres.
SPACING = {"static": 0.2, "circular": 0.2, "passby": 5.0, "two": 0.2, "distance": 5.0, "ambient": 5.0, "free": 0.2}

KEY_FIELDS = {
    "static": ("vehicle", "distance_m", "angle_deg", "engine", "repeat_no"),
    "circular": ("vehicle", "direction", "repeat_no"),
    "passby": ("vehicle", "speed_kmh", "direction", "repeat_no"),
    "two": ("vehicle", "vehicle_b", "separation_deg", "repeat_no"),
    "distance": ("vehicle", "distance_m", "engine", "repeat_no"),
    "ambient": ("moment",),
}


def build_plan() -> list[dict]:
    """All items; the repeats of one setup follow each other, so nothing has to be moved between them."""
    return [{**c, "repeat_no": n} if c["scenario"] != "ambient" else c
            for c in _setups() for n in range(1, REPEATS + 1 if c["scenario"] != "ambient" else 2)]


def _setups() -> list[dict]:
    plan = [{"scenario": "ambient", "moment": "start"}]
    for v in VEHICLES:
        for d in (5.0, 10.0):
            for a in range(0, 360, 45):
                for e in planned_engines(v):
                    plan.append({"scenario": "static", "vehicle": v, "distance_m": d, "angle_deg": a, "engine": e})
    for v in VEHICLES:
        for d in (5.0, 10.0, 20.0):
            for e in planned_engines(v):
                plan.append({"scenario": "distance", "vehicle": v, "distance_m": d, "engine": e})
    for v in VEHICLES:
        for direction in ("cw", "ccw"):
            plan.append({"scenario": "circular", "vehicle": v, "distance_m": 10.0, "speed_kmh": 10,
                         "direction": direction, "laps": 3})
    for v in VEHICLES:
        for speed in (20, 30):
            for direction in ("lr", "rl"):
                plan.append({"scenario": "passby", "vehicle": v, "distance_m": 7.5, "speed_kmh": speed,
                             "direction": direction})
    for a, b in combinations(VEHICLES, 2):
        for sep in (180, 90, 45):
            plan.append({"scenario": "two", "vehicle": a, "vehicle_b": b, "distance_m": 10.0, "separation_deg": sep,
                         "engine": "idle"})
    plan.append({"scenario": "ambient", "moment": "end"})
    return plan


def plan_key(c: dict) -> tuple | None:
    fields = KEY_FIELDS.get(c.get("scenario"))
    if fields is None:
        return None
    if c["scenario"] == "two":      # the order of the two vehicles does not matter
        pair = sorted([c.get("vehicle", ""), c.get("vehicle_b", "")])
        return ("two", *pair, c.get("separation_deg"), c.get("repeat_no"))
    return (c["scenario"], *(c.get(f) for f in fields))


def direction_text(c: dict) -> str:
    return {"cw": "clockwise", "ccw": "counter-clockwise", "lr": "left → right", "rl": "right → left"}.get(
        c.get("direction"), "")


def describe(c: dict) -> str:
    """One line for tables, without the scenario name."""
    text = _describe_setup(c)
    return f"{text}, repeat {c['repeat_no']}" if c.get("repeat_no") else text


def _describe_setup(c: dict) -> str:
    s = c["scenario"]
    v = VEHICLES.get(c.get("vehicle"), "")
    d = f"{c.get('distance_m', 0):g} m"
    if s == "static":
        return f"{v}, {d}, {c['angle_deg']}°, {ENGINES[c['engine']]}"
    if s == "distance":
        return f"{v}, {d}, {ENGINES[c['engine']]}"
    if s == "circular":
        return f"{v}, radius {d}, {direction_text(c)}"
    if s == "passby":
        return f"{v}, {c['speed_kmh']} km/h, {direction_text(c)}"
    if s == "two":
        return f"{v} + {VEHICLES[c['vehicle_b']]}, {d}, {c['separation_deg']}° apart"
    if s == "ambient":
        return f"{'Start' if c['moment'] == 'start' else 'End'} of session"
    return c.get("notes", "")[:60] or v


def slug(c: dict) -> str:
    """File name part, e.g. static_car1_5m_az045_idle (azNNN is read by Drone/host/tools/calibrate.py)."""
    s = c["scenario"]
    d = f"{c.get('distance_m', 0):g}m".replace(".", "p")
    parts = {
        "static": lambda: [c["vehicle"], d, f"az{c['angle_deg']:03d}", c["engine"]],
        "distance": lambda: [c["vehicle"], d, c["engine"]],
        "circular": lambda: [c["vehicle"], d, c["direction"]],
        "passby": lambda: [c["vehicle"], f"{c['speed_kmh']}kmh", c["direction"]],
        "two": lambda: [c["vehicle"], c["vehicle_b"], d, f"sep{c['separation_deg']:03d}"],
        "ambient": lambda: [c["moment"]],
        "free": lambda: [],
    }[s]()
    repeat = [f"r{c['repeat_no']}"] if c.get("repeat_no") else []
    return "_".join([s, *parts, *repeat])


def true_angles(c: dict, array_key: str, both: bool) -> list[float]:
    """Expected azimuth(s) relative to the 0° axis of one array; empty if it is not fixed."""
    s = c["scenario"]
    if s == "static":
        return [float(c["angle_deg"])]
    if s == "two":
        a = float(c.get("angle_deg", 0))
        return [a, (a + c["separation_deg"]) % 360]
    if s == "distance" and both:
        # The vehicle is in front of the midpoint, so the left array sees it to the right (+).
        a = math.degrees(math.atan2(c["spacing_m"] / 2, c["distance_m"]))
        return [a if c.get("left_array") == array_key else 360 - a]
    if s == "distance":
        return [0.0]
    return []


def marker_labels(c: dict) -> list[str]:
    """Ground markers in the order in which the vehicle reaches them."""
    if c["scenario"] == "passby":
        return ["-20 m", "0 m", "+20 m"]
    if c["scenario"] == "circular":
        order = [0, 90, 180, 270] if c["direction"] == "cw" else [0, 270, 180, 90]
        laps = int(c.get("laps", 3))
        return [f"lap {n + 1}, {a}°" for n in range(laps) for a in order] + ["end, 0°"]
    return []


def triangulate(az_left: float, az_right: float, spacing: float) -> tuple[float, float] | None:
    """Source position (x right, y front; origin = midpoint) from the bearings of two arrays."""
    l, r = math.radians(az_left), math.radians(az_right)
    cross = math.sin(l - r)         # sine of the angle between the two bearings
    if abs(cross) < math.sin(math.radians(3)):
        return None                 # almost parallel: distance is unreliable
    # (-s/2, 0) + a * (sin l, cos l) = (s/2, 0) + b * (sin r, cos r)
    a = -spacing * math.cos(r) / math.sin(r - l)
    b = -spacing * math.cos(l) / math.sin(r - l)
    if a <= 0 or b <= 0:
        return None
    return -spacing / 2 + a * math.sin(l), a * math.cos(l)
