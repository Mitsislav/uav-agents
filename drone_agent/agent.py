"""
UAV Mission Agent

Executes mission segments via PX4/MAVSDK and coordinates
with the Mission Continuity Service (backend) via HTTP REST.

Usage:
    # drone_1 starts mission, hands over after segment 1
    python agent.py --drone-id=drone_1 --handover-after=1 --handover-to=drone_2

    # drone_2 takes over and finishes
    python agent.py --drone-id=drone_2

    # Reset mission first
    python agent.py --drone-id=drone_1 --reset

    # With custom backend and PX4 address
    BACKEND_URL=http://smartspace:8000 PX4_ADDRESS=udp://:14541 python agent.py --drone-id=drone_2

Environment variables:
    BACKEND_URL     Backend service URL (default: http://localhost:8000)
    PX4_ADDRESS     PX4 SITL connection string (default: udp://:14540)
    HEARTBEAT_SEC   Heartbeat interval in seconds (default: 5)
    LOW_BATTERY_PCT Battery threshold for auto-handover (default: 25.0)
"""

import asyncio
import os
import sys
import random

from drone_agent.backend_client import (
    get_mission_state,
    reset_mission,
    start_mission,
    finish_mission,
    send_heartbeat,
    save_checkpoint,
    request_handover,
    accept_handover,
    health_check,
)
from drone_agent.flight_helpers import (
    connect_drone,
    arm_and_takeoff,
    start_offboard,
    move_velocity,
    goto_position_ned,
    stop_and_land,
    get_position_dict,
    get_battery_level,
)

from drone_agent.zone_properties import CAMPUS_MISSION_SEGMENTS as MISSION_SEGMENTS

from drone_agent.zone_properties import sample_zone, aggregate_samples

# ── Configuration ─────────────────────────────────────

PX4_ADDRESS = os.getenv("PX4_ADDRESS", "udp://:14540")
HEARTBEAT_SEC = int(os.getenv("HEARTBEAT_SEC", "5"))
LOW_BATTERY_PCT = float(os.getenv("LOW_BATTERY_PCT", "25.0"))

# ── Heartbeat background task ─────────────────────────

async def heartbeat_loop(drone_id: str, drone, stop_event: asyncio.Event):
    """Periodically send heartbeat to the backend with battery and position."""
    while not stop_event.is_set():
        try:
            battery = await get_battery_level(drone)
            position = await get_position_dict(drone)

            send_heartbeat(
                drone_id=drone_id,
                battery_level=battery,
                position=position,
                connection_status="online",
            )
        except Exception as e:
            print(f"  [heartbeat] Warning: {e}", flush=True)

        await asyncio.sleep(HEARTBEAT_SEC)


# ── Simulated measurement ─────────────────────────────

def simulate_measurement() -> dict:
    """Generate a simulated sensor measurement (temperature + humidity)."""
    return {
        "temperature_c": round(18.0 + random.uniform(-3, 5), 1),
        "humidity_pct": round(55.0 + random.uniform(-10, 15), 1),
    }


# ── Pre-flight check ──────────────────────────────────

def should_this_drone_run(drone_id: str, state: dict) -> tuple[bool, str]:
    """
    Check if this drone should proceed based on current mission state.
    Returns (should_run, action) where action is one of:
      'start', 'resume', 'accept_handover', 'crash_recovery'
    """
    status = state.get("status", "not_started")
    active = state.get("active_drone_id")

    if status == "finished":
        print("Mission already finished. Use --reset to start a new one.", flush=True)
        return False, ""

    # Case 1: Handover pending for this drone
    if state.get("handover_required") and state.get("handover_to") == drone_id:
        print(f"{drone_id} is the designated handover target.", flush=True)
        return True, "accept_handover"

    # Case 2: No active drone — fresh start or after reset
    if active is None:
        print(f"No active drone. {drone_id} will start the mission.", flush=True)
        return True, "start"

    # Case 3: This drone is already the active owner
    if active == drone_id:
        print(f"{drone_id} is already the active drone. Resuming.", flush=True)
        return True, "resume"

    # Case 4: Another drone is active but might have crashed (lease expired)
    # The backend handles lease check on /mission/start
    print(
        f"Mission owned by {active}. Attempting start "
        f"(backend will check lease)...",
        flush=True,
    )
    return True, "crash_recovery"


# ── Main mission logic ────────────────────────────────

async def run_agent(
    drone_id: str,
    reset: bool = False,
    handover_after_segment: int | None = None,
    handover_to: str | None = None,
    handover_reason: str = "low_battery",
):
    """Main agent loop: connect, fly segments, checkpoint, handover if needed."""

    # 0. Health check
    try:
        h = health_check()
        print(f"Backend healthy: {h}", flush=True)
    except Exception as e:
        print(f"ERROR: Cannot reach backend: {e}", flush=True)
        print(f"  Make sure BACKEND_URL is correct (current: {os.getenv('BACKEND_URL', 'http://localhost:8000')})", flush=True)
        return

    # 1. Optional reset
    if reset:
        state = reset_mission()
        print(f"Mission reset: {state['status']}", flush=True)

    # 2. Check if this drone should run
    state = get_mission_state()
    print(f"\nMission state: status={state['status']}, "
          f"active={state.get('active_drone_id')}, "
          f"completed={state.get('completed_segments')}", flush=True)

    should_run, action = should_this_drone_run(drone_id, state)
    if not should_run:
        return

    # 3. Register with backend
    if action == "accept_handover":
        state = accept_handover(drone_id)
        print(f"Handover accepted. {drone_id} is now active.", flush=True)
    else:
        try:
            state = start_mission(drone_id)
            print(f"Mission started/resumed by {drone_id}.", flush=True)
        except Exception as e:
            print(f"Cannot start mission: {e}", flush=True)
            return

    # 4. Connect to PX4
    drone = await connect_drone(PX4_ADDRESS)

    # Signal "airborne" the instant target altitude is reached, so the backend
    # measures startup+takeoff downtime accurately (no offboard/settle overhead).
    def _signal_airborne():
        try:
            send_heartbeat(
                drone_id=drone_id,
                connection_status="online",
                phase="airborne",
            )
            print("  [downtime] airborne signal sent to backend.", flush=True)
        except Exception as e:
            print(f"  [downtime] Warning: could not send airborne signal: {e}", flush=True)

    await arm_and_takeoff(drone, on_airborne=_signal_airborne)
    await start_offboard(drone)

    # 5. Start heartbeat background task
    stop_heartbeat = asyncio.Event()
    heartbeat_task = asyncio.create_task(
        heartbeat_loop(drone_id, drone, stop_heartbeat)
    )

    try:
        completed = set(state.get("completed_segments", []))

        for segment in MISSION_SEGMENTS:
            seg_id = segment["id"]

            # Skip already completed segments
            if seg_id in completed:
                print(f"Skipping already completed segment {seg_id}.", flush=True)
                continue

            # Execute the segment: fly to its ABSOLUTE waypoint (handover-safe)
            await goto_position_ned(
                drone,
                north_m=segment["north_m"],
                east_m=segment["east_m"],
                down_m=segment["down_m"],
                yaw_deg=segment["yaw_deg"],
                label=segment["label"],
            )

            # Get current position
            position = await get_position_dict(drone)

            # Zone-based measurement: aggregate samples collected during segment
            samples = [sample_zone(seg_id) for _ in range(12)]  # ~12 samples (6s / 0.5s)
            measurement = aggregate_samples(samples)

            # Save checkpoint to backend
            state = save_checkpoint(
                drone_id=drone_id,
                segment_id=seg_id,
                position=position,
                measurement=measurement,
                measurement_synced=True,
            )
            print(
                f"Checkpoint saved: segment={seg_id}, "
                f"temp={measurement['temperature_c']}°C, "
                f"humidity={measurement['humidity_pct']}%",
                flush=True,
            )

            # Check if handover is needed
            if handover_after_segment is not None and seg_id == handover_after_segment:
                target = handover_to or "drone_2"
                state = request_handover(
                    from_drone_id=drone_id,
                    to_drone_id=target,
                    after_segment=seg_id,
                    reason=handover_reason,
                )
                print(
                    f"Handover requested: {drone_id} -> {target} "
                    f"(after segment {seg_id}, reason: {handover_reason})",
                    flush=True,
                )
                return  # Stop flying — the other drone will continue

            # Check force_handover flag from backend (operator Web UI)
            state = get_mission_state()
            if state.get("force_handover_requested"):
                target = state.get("handover_to") or handover_to or "drone_2"
                state = request_handover(
                    from_drone_id=drone_id,
                    to_drone_id=target,
                    after_segment=seg_id,
                    reason="operator_request",
                )
                print(
                    f"Force handover (operator): {drone_id} -> {target}",
                    flush=True,
                )
                return

        # All segments done — finish mission
        state = finish_mission(drone_id)
        print(f"Mission completed successfully by {drone_id}.", flush=True)

    finally:
        # Stop heartbeat and land
        stop_heartbeat.set()
        heartbeat_task.cancel()
        try:
            await heartbeat_task
        except asyncio.CancelledError:
            pass
        await stop_and_land(drone)


# ── CLI ───────────────────────────────────────────────

def parse_args():
    drone_id = None
    reset = False
    handover_after = None
    handover_to = None
    handover_reason = "low_battery"

    for arg in sys.argv[1:]:
        if arg == "--reset":
            reset = True
        elif arg.startswith("--drone-id="):
            drone_id = arg.split("=", 1)[1]
        elif arg.startswith("--handover-after="):
            handover_after = int(arg.split("=", 1)[1])
        elif arg.startswith("--handover-to="):
            handover_to = arg.split("=", 1)[1]
        elif arg.startswith("--handover-reason="):
            handover_reason = arg.split("=", 1)[1]

    if drone_id is None:
        print("Usage: python -m drone_agent.agent --drone-id=drone_1 [options]")
        print("\nOptions:")
        print("  --reset                    Reset mission before starting")
        print("  --handover-after=N         Request handover after segment N")
        print("  --handover-to=DRONE_ID     Target drone for handover")
        print("  --handover-reason=REASON   low_battery | operator_request")
        print("\nEnvironment variables:")
        print("  BACKEND_URL    (default: http://localhost:8000)")
        print("  PX4_ADDRESS    (default: udp://:14540)")
        print("  HEARTBEAT_SEC  (default: 5)")
        sys.exit(1)

    return drone_id, reset, handover_after, handover_to, handover_reason


async def main():
    drone_id, reset, handover_after, handover_to, reason = parse_args()

    await run_agent(
        drone_id=drone_id,
        reset=reset,
        handover_after_segment=handover_after,
        handover_to=handover_to,
        handover_reason=reason,
    )


if __name__ == "__main__":
    asyncio.run(main())
