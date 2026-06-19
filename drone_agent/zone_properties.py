"""
Zone-based sensor properties for the campus surveillance world v2.

Axis mapping (CORRECTED — world is ENU):
  PX4 NED North = SDF +Y
  PX4 NED East  = SDF +X
  (The old "North=+X" note was wrong; building poses already follow North=+Y.)

Layout (NED coordinates, North/East, relative to pad at 0,0):
  Wing A: (North=+10, East=0)   — brown, warm   [SDF pose 0 10]
  Wing B: (North=0,   East=+12) — blue,  cool   [SDF pose 12 0]
  Wing C: (North=-10, East=0)   — green, hot    [SDF pose 0 -10]

Mission path — ABSOLUTE NED waypoints (metres from the drone home/spawn):
  Segment 1: go to Wing A  (North=+10, East=0)
  Segment 2: go to Wing B  (North=0,   East=+12)
  Segment 3: go to Wing C  (North=-10, East=0)
Absolute targets (not relative velocity moves) so a RESUMING replica that
takes off from the pad still flies to the correct building.

Spawn points:
  drone_1: PX4_GZ_MODEL_POSE="0,-1"
  drone_2: PX4_GZ_MODEL_POSE="0,1"

Takeoff altitude: 8m (set in flight_helpers.py TAKEOFF_ALT)
"""

import random

# Base environmental properties per zone/segment
ZONE_PROPERTIES = {
    1: {
        "name": "Wing A",
        "description": "Warm building, moderate humidity",
        "temperature_c": 24.5,
        "humidity_pct": 58.0,
        "temp_noise": 0.8,
        "humidity_noise": 3.0,
    },
    2: {
        "name": "Wing B",
        "description": "Cool building, high humidity",
        "temperature_c": 19.2,
        "humidity_pct": 71.0,
        "temp_noise": 0.5,
        "humidity_noise": 4.0,
    },
    3: {
        "name": "Wing C",
        "description": "Hot building, low humidity",
        "temperature_c": 31.0,
        "humidity_pct": 45.0,
        "temp_noise": 1.2,
        "humidity_noise": 2.5,
    },
}

# Mission segments aligned with the campus world v2
CAMPUS_MISSION_SEGMENTS = [
    # Each segment is an ABSOLUTE waypoint in the drone's local NED frame
    # (metres from its home/spawn), flown via position control. This makes the
    # path correct even for a replica that resumes the mission from the pad.
    {"id": 1, "label": "Segment 1 - survey Wing A", "north_m": 10.0,  "east_m": 0.0,  "down_m": -8.0, "yaw_deg": 0.0},
    {"id": 2, "label": "Segment 2 - survey Wing B", "north_m": 0.0,   "east_m": 12.0, "down_m": -8.0, "yaw_deg": 0.0},
    {"id": 3, "label": "Segment 3 - survey Wing C", "north_m": -10.0, "east_m": 0.0,  "down_m": -8.0, "yaw_deg": 0.0},
]


def sample_zone(zone_id: int) -> dict:
    """Take a single noisy sensor sample for the given zone."""
    zone = ZONE_PROPERTIES[zone_id]
    return {
        "temperature_c": zone["temperature_c"] + random.uniform(
            -zone["temp_noise"], zone["temp_noise"]
        ),
        "humidity_pct": zone["humidity_pct"] + random.uniform(
            -zone["humidity_noise"], zone["humidity_noise"]
        ),
    }


def aggregate_samples(samples: list[dict]) -> dict:
    """Compute average measurement from a list of samples."""
    n = len(samples)
    if n == 0:
        return {"temperature_c": 0.0, "humidity_pct": 0.0}

    avg_temp = sum(s["temperature_c"] for s in samples) / n
    avg_hum = sum(s["humidity_pct"] for s in samples) / n

    return {
        "temperature_c": round(avg_temp, 2),
        "humidity_pct": round(avg_hum, 2),
    }
