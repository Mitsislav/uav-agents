"""
HTTP client for the Mission Continuity Service (backend).

Replaces the local state_manager.py — all state operations
are now remote REST calls to the dockerized FastAPI service.
"""

import os
import httpx

BACKEND_URL = os.getenv("BACKEND_URL", "http://localhost:8000")

# Timeout: 10s connect, 30s read (for slow networks)
TIMEOUT = httpx.Timeout(10.0, read=30.0)


def _url(path: str) -> str:
    return f"{BACKEND_URL}{path}"


# ── Read ──────────────────────────────────────────────

def get_mission_state() -> dict:
    """GET /mission/state"""
    r = httpx.get(_url("/mission/state"), timeout=TIMEOUT)
    r.raise_for_status()
    return r.json()


# ── Lifecycle ─────────────────────────────────────────

def reset_mission() -> dict:
    """POST /mission/reset"""
    r = httpx.post(_url("/mission/reset"), timeout=TIMEOUT)
    r.raise_for_status()
    return r.json()


def start_mission(drone_id: str) -> dict:
    """POST /mission/start"""
    r = httpx.post(_url("/mission/start"), json={"drone_id": drone_id}, timeout=TIMEOUT)
    r.raise_for_status()
    return r.json()


def finish_mission(drone_id: str) -> dict:
    """POST /mission/finish"""
    r = httpx.post(_url("/mission/finish"), json={"drone_id": drone_id}, timeout=TIMEOUT)
    r.raise_for_status()
    return r.json()


# ── Heartbeat ─────────────────────────────────────────

def send_heartbeat(
    drone_id: str,
    battery_level: float | None = None,
    position: dict | None = None,
    connection_status: str | None = None,
    phase: str | None = None,
) -> dict:
    """POST /mission/heartbeat"""
    payload: dict = {"drone_id": drone_id}
    if battery_level is not None:
        payload["battery_level"] = battery_level
    if position is not None:
        payload["position"] = position
    if connection_status is not None:
        payload["connection_status"] = connection_status
    if phase is not None:
        payload["phase"] = phase

    r = httpx.post(_url("/mission/heartbeat"), json=payload, timeout=TIMEOUT)
    r.raise_for_status()
    return r.json()


# ── Checkpoint ────────────────────────────────────────

def save_checkpoint(
    drone_id: str,
    segment_id: int,
    position: dict | None = None,
    measurement: dict | None = None,
    measurement_synced: bool = True,
) -> dict:
    """POST /mission/checkpoint"""
    payload: dict = {
        "drone_id": drone_id,
        "segment_id": segment_id,
        "measurement_synced": measurement_synced,
    }
    if position is not None:
        payload["position"] = position
    if measurement is not None:
        payload["measurement"] = measurement

    r = httpx.post(_url("/mission/checkpoint"), json=payload, timeout=TIMEOUT)
    r.raise_for_status()
    return r.json()


# ── Handover ──────────────────────────────────────────

def request_handover(
    from_drone_id: str,
    to_drone_id: str,
    after_segment: int,
    reason: str = "low_battery",
) -> dict:
    """POST /mission/handover/request"""
    payload = {
        "from_drone_id": from_drone_id,
        "to_drone_id": to_drone_id,
        "after_segment": after_segment,
        "reason": reason,
    }
    r = httpx.post(_url("/mission/handover/request"), json=payload, timeout=TIMEOUT)
    r.raise_for_status()
    return r.json()


def accept_handover(drone_id: str) -> dict:
    """POST /mission/handover/accept"""
    r = httpx.post(_url("/mission/handover/accept"), json={"drone_id": drone_id}, timeout=TIMEOUT)
    r.raise_for_status()
    return r.json()


# ── Disconnect / Reconnect ────────────────────────────

def report_disconnect(drone_id: str) -> dict:
    """POST /mission/disconnect"""
    r = httpx.post(_url("/mission/disconnect"), json={"drone_id": drone_id}, timeout=TIMEOUT)
    r.raise_for_status()
    return r.json()


def report_reconnect(drone_id: str) -> dict:
    """POST /mission/reconnect"""
    r = httpx.post(_url("/mission/reconnect"), json={"drone_id": drone_id}, timeout=TIMEOUT)
    r.raise_for_status()
    return r.json()


# ── Health ────────────────────────────────────────────

def health_check() -> dict:
    """GET /health"""
    r = httpx.get(_url("/health"), timeout=TIMEOUT)
    r.raise_for_status()
    return r.json()
