"""
Shared flight helpers for PX4 / MAVSDK operations.

Contains reusable async functions: connect, arm, takeoff,
offboard velocity movement, hover, and land.
"""

import asyncio
import time
from mavsdk import System
from mavsdk.offboard import OffboardError, VelocityNedYaw, PositionNedYaw


TAKEOFF_ALT = 8.0
TAKEOFF_TIMEOUT_S = 30.0       # safety net so the agent never hangs forever
TAKEOFF_LOG_EVERY_S = 1.0      # how often to print current altitude while climbing


async def connect_drone(address: str = "udp://:14540") -> System:
    """Connect to PX4 SITL and wait for first heartbeat."""
    drone = System()
    print(f"Connecting to PX4 SITL ({address}) ...", flush=True)
    await drone.connect(system_address=address)

    print("Waiting for connection...", flush=True)
    async for state in drone.core.connection_state():
        if state.is_connected:
            print("Connected!", flush=True)
            break

    return drone


async def arm_and_takeoff(drone: System, altitude: float = TAKEOFF_ALT, on_airborne=None):
    """
    Arm, set takeoff altitude, take off, and wait until target altitude.

    Improvements over the naive implementation:
      - Boost the position telemetry rate to 5 Hz so the climb is detected
        promptly (default is ~1 Hz, which makes takeoff feel like a hang).
      - Print the current altitude every second so the operator sees progress.
      - Hard timeout after TAKEOFF_TIMEOUT_S so a failed takeoff doesn't
        leave the agent blocked forever — it returns and lets the caller
        decide what to do.
    """
    print("Arming...", flush=True)
    await drone.action.arm()

    print(f"Setting takeoff altitude to {altitude} m...", flush=True)
    await drone.action.set_takeoff_altitude(altitude)

    # Bump telemetry rate; ignore failures (older PX4 / unsupported configs).
    try:
        await drone.telemetry.set_rate_position(5.0)
    except Exception as e:
        print(f"  (note: could not raise position rate: {e})", flush=True)

    print("Taking off...", flush=True)
    await drone.action.takeoff()

    start = time.monotonic()
    last_log = 0.0

    async for pos in drone.telemetry.position():
        alt = pos.relative_altitude_m
        now = time.monotonic()

        if now - last_log >= TAKEOFF_LOG_EVERY_S:
            print(f"  climbing... alt={alt:.2f} m / target={altitude} m", flush=True)
            last_log = now

        if alt >= altitude - 0.4:
            print(f"Target altitude reached ({alt:.2f} m, took {now - start:.1f}s).", flush=True)
            # Fire the airborne callback at the *actual* altitude moment (before the
            # settle sleep / offboard setup) so downtime accounting is accurate.
            if on_airborne is not None:
                try:
                    on_airborne()
                except Exception as e:
                    print(f"  (note: on_airborne callback failed: {e})", flush=True)
            break

        if now - start > TAKEOFF_TIMEOUT_S:
            print(
                f"WARNING: takeoff timeout after {TAKEOFF_TIMEOUT_S}s "
                f"(stuck at {alt:.2f} m). Continuing anyway.",
                flush=True,
            )
            break

        await asyncio.sleep(0.2)

    await asyncio.sleep(2)


async def start_offboard(drone: System):
    """Send initial setpoint and start Offboard mode."""
    print("Preparing Offboard mode...", flush=True)
    await drone.offboard.set_velocity_ned(
        VelocityNedYaw(0.0, 0.0, 0.0, 0.0)
    )

    try:
        print("Starting Offboard...", flush=True)
        await drone.offboard.start()
    except OffboardError as e:
        print(f"Offboard start failed: {e._result.result}", flush=True)
        print("Landing for safety...", flush=True)
        await drone.action.land()
        await asyncio.sleep(8)
        raise


async def move_velocity(
    drone: System,
    north_m_s: float,
    east_m_s: float,
    down_m_s: float,
    yaw_deg: float,
    duration_s: float,
    label: str,
):
    """Execute a velocity movement for a given duration."""
    print(f"Starting segment: {label}", flush=True)
    print(
        f"  Velocity command -> north={north_m_s}, east={east_m_s}, "
        f"down={down_m_s}, yaw={yaw_deg}",
        flush=True,
    )

    await drone.offboard.set_velocity_ned(
        VelocityNedYaw(north_m_s, east_m_s, down_m_s, yaw_deg)
    )

    steps = int(duration_s / 0.5)
    for i in range(steps):
        print(f"  {label}: t={(i + 1) * 0.5:.1f}s", flush=True)
        await asyncio.sleep(0.5)

    print(f"Finished segment: {label}", flush=True)


async def _ned_position_once(drone: System):
    """Return a single NED position sample (north_m, east_m, down_m)."""
    async for pv in drone.telemetry.position_velocity_ned():
        return pv.position


async def goto_position_ned(
    drone: System,
    north_m: float,
    east_m: float,
    down_m: float,
    yaw_deg: float,
    label: str,
    tolerance_m: float = 0.7,
    timeout_s: float = 45.0,
):
    """Fly to an ABSOLUTE NED waypoint (relative to the drone home) using
    Offboard position control, until within tolerance or timeout.

    Position setpoints are re-sent at ~5 Hz so PX4 stays in Offboard mode.
    Using absolute targets (instead of velocity-for-duration) keeps the path
    correct for a replica that resumes the mission from a different takeoff
    point than the previous executor.
    """
    print(f"Starting segment: {label}", flush=True)
    print(f"  Target NED -> north={north_m}, east={east_m}, down={down_m}", flush=True)

    start = time.monotonic()
    last_log = 0.0
    while True:
        await drone.offboard.set_position_ned(
            PositionNedYaw(north_m, east_m, down_m, yaw_deg)
        )
        pos = await _ned_position_once(drone)
        dist = ((pos.north_m - north_m) ** 2 + (pos.east_m - east_m) ** 2) ** 0.5
        now = time.monotonic()

        if now - last_log >= 1.0:
            print(f"  {label}: dist={dist:.2f} m (n={pos.north_m:.1f}, e={pos.east_m:.1f})", flush=True)
            last_log = now

        if dist <= tolerance_m:
            print(f"Reached waypoint: {label} (dist={dist:.2f} m, took {now - start:.1f}s).", flush=True)
            break
        if now - start > timeout_s:
            print(f"WARNING: waypoint timeout for {label} (dist={dist:.2f} m). Continuing.", flush=True)
            break
        await asyncio.sleep(0.2)

    # brief settle so the sensor sampling happens while hovering on target
    await asyncio.sleep(1.0)


async def stop_and_land(drone: System):
    """Stop Offboard, hover briefly, and land."""
    print("Stopping movement and hovering...", flush=True)
    await drone.offboard.set_velocity_ned(
        VelocityNedYaw(0.0, 0.0, 0.0, 0.0)
    )
    await asyncio.sleep(2)

    print("Stopping Offboard...", flush=True)
    try:
        await drone.offboard.stop()
    except OffboardError as e:
        print(f"Offboard stop failed: {e._result.result}", flush=True)

    print("Landing...", flush=True)
    await drone.action.land()
    await asyncio.sleep(8)


async def get_position_dict(drone: System) -> dict:
    """Get current position as a dict matching the backend Position model."""
    async for pos in drone.telemetry.position():
        return {
            "north_m": pos.latitude_deg,   # simplified; in SITL this is fine
            "east_m": pos.longitude_deg,
            "down_m": -pos.relative_altitude_m,
            "yaw_deg": 0.0,
        }


async def get_battery_level(drone: System) -> float:
    """
    Get current battery level as a fraction in [0, 1].

    MAVSDK's `battery.remaining_percent` is reported as 0-100 (percent) in
    recent versions and as 0-1 (fraction) in older ones. We normalize to a
    fraction so the backend / UI contract stays consistent regardless of
    which MAVSDK version is in use.
    """
    async for battery in drone.telemetry.battery():
        raw = battery.remaining_percent
        if raw is None:
            return 0.0
        # Treat anything > 1.0 as the 0-100 percent convention.
        return raw / 100.0 if raw > 1.0 else raw
