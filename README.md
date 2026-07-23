# UAV Mission Agents

Two UAV agent services (`drone_1`, `drone_2`) that execute scanning missions
by communicating with the [Mission Continuity Service](https://github.com/Mitsislav/uav-mission-continuity)
backend via HTTP REST, and controlling PX4 SITL drones via MAVSDK.

## Architecture

```
                    ┌──────────────────────────┐
                    │  Mission Continuity      │
                    │  Service (FastAPI)       │
                    │  http://smartspace:8000  │
                    └──────────┬───────────────┘
                               │ HTTP REST
                    ┌──────────┴───────────────┐
                    │                          │
              ┌─────┴─────┐            ┌───────┴───┐
              │ drone_1   │            │ drone_2   │
              │ agent.py  │            │ agent.py  │
              └─────┬─────┘            └─────┬─────┘
                    │ MAVLink                 │ MAVLink
              ┌─────┴─────┐            ┌─────┴─────┐
              │ PX4 SITL  │            │ PX4 SITL  │
              │ :14540    │            │ :14541    │
              └───────────┘            └───────────┘
```

## Measured Results

Four scenarios were run against the deployed backend. Service downtime — the time the
mission produced no new measurements:

| Scenario | Total data gap |
| --- | --- |
| Planned handover (CLI, low battery) | 39.6 s |
| Operator-triggered handover | 39.0 s |
| Crash / disconnect recovery | 81.5 s |

Startup + takeoff stayed constant at 13.7–14.6 s across all runs; the extra cost of crash
recovery comes entirely from failure detection (lease expiry). Measurements from the
replacement drone stayed within ±0.25 °C and ±1.14 % of zone reference values.

Full decomposition and analysis:
[uav-mission-continuity](https://github.com/Mitsislav/uav-mission-continuity#evaluation-results)

## Project Structure

```
uav-agents/
├── drone_agent/
│   ├── __init__.py
│   ├── __main__.py          # Entry point for python -m drone_agent
│   ├── agent.py             # Main mission execution logic
│   ├── backend_client.py    # HTTP client for the backend REST API
│   └── flight_helpers.py    # PX4/MAVSDK flight operations
├── Dockerfile
├── docker-compose.yml
├── requirements.txt
└── README.md
```

## What Changed from the Local Scripts

| Local (scenario scripts)        | Remote (agent)                          |
|---------------------------------|-----------------------------------------|
| `state_manager.load_state()`    | `backend_client.get_mission_state()`    |
| `state_manager.save_state()`    | `backend_client.save_checkpoint()`      |
| `state_manager.reset_state()`   | `backend_client.reset_mission()`        |
| Direct JSON file read/write     | HTTP REST calls to backend              |
| No heartbeat                    | Background heartbeat every 5s           |
| No battery check                | Battery level sent with heartbeat       |
| No measurements                 | Simulated temp/humidity per checkpoint  |
| No force_handover check         | Checks `force_handover_requested` flag  |

## Quick Start (Local / WSL)

### Prerequisites
- Python 3.11+ with `mavsdk` in a virtualenv
- PX4 SITL + Gazebo running
- Mission Continuity Service running (locally or on SmartSpace)

### 1. Install dependencies

```bash
cd uav-agents
source ~/thesis-venv/bin/activate
pip install -r requirements.txt
```

### 2. Start the backend (if local)

```bash
cd ../UAV-MISSION-CONTINUITY
docker compose up --build -d
```

### 3. Run Scenario: Basic Mission (single drone)

```bash
# Terminal 1: PX4
cd ~/PX4-Autopilot && make px4_sitl gz_x500

# Terminal 2: Agent
export BACKEND_URL=http://localhost:8000
python -m drone_agent --drone-id=drone_1 --reset
```

### 4. Run Scenario: Handover (drone_1 → drone_2)

```bash
# Terminal 2: drone_1 does segment 1, then hands over
python -m drone_agent --drone-id=drone_1 --reset \
    --handover-after=1 --handover-to=drone_2

# (restart PX4 if single-instance, or use second PX4 on :14541)

# Terminal 3: drone_2 takes over
python -m drone_agent --drone-id=drone_2
```

### 5. Run with Remote Backend (SmartSpace)

```bash
export BACKEND_URL=http://<SMARTSPACE_IP>:8000
python -m drone_agent --drone-id=drone_1 --reset
```

## Docker Usage

### Build the agent image

```bash
docker build -t uav-agent .
```

### Run with Docker

```bash
# drone_1: reset + handover after segment 1
docker run --network=host \
    -e BACKEND_URL=http://localhost:8000 \
    -e PX4_ADDRESS=udp://:14540 \
    uav-agent --drone-id=drone_1 --reset --handover-after=1 --handover-to=drone_2

# drone_2: take over
docker run --network=host \
    -e BACKEND_URL=http://localhost:8000 \
    -e PX4_ADDRESS=udp://:14541 \
    uav-agent --drone-id=drone_2
```

### Full Stack with Docker Compose

```bash
# Edit docker-compose.yml to adjust the backend build path
docker compose up mission-service -d

# Run drone_1
docker compose run drone1 --drone-id=drone_1 --reset --handover-after=1 --handover-to=drone_2

# Run drone_2
docker compose run drone2 --drone-id=drone_2
```

## Multi-Vehicle PX4 Setup

To run two PX4 instances simultaneously in Gazebo:

```bash
# Terminal 1: First PX4 instance (drone_1)
cd ~/PX4-Autopilot
PX4_SYS_AUTOSTART=4001 PX4_GZ_MODEL_POSE="0,0" \
    make px4_sitl gz_x500

# Terminal 2: Second PX4 instance (drone_2)
cd ~/PX4-Autopilot
PX4_SYS_AUTOSTART=4001 PX4_GZ_MODEL_POSE="5,0" \
    PX4_SIM_MODEL=gz_x500 INSTANCE=1 \
    ./build/px4_sitl_default/bin/px4 -i 1
```

The second instance listens on port `14541` (14540 + instance).

Then run the agents with:
```bash
PX4_ADDRESS=udp://:14540 python -m drone_agent --drone-id=drone_1
PX4_ADDRESS=udp://:14541 python -m drone_agent --drone-id=drone_2
```

## Environment Variables

| Variable        | Default                  | Description                          |
|-----------------|--------------------------|--------------------------------------|
| `BACKEND_URL`   | `http://localhost:8000`  | Mission Continuity Service URL       |
| `PX4_ADDRESS`   | `udp://:14540`           | PX4 SITL connection string           |
| `HEARTBEAT_SEC` | `5`                      | Heartbeat interval (seconds)         |
| `LOW_BATTERY_PCT`| `25.0`                  | Battery threshold for auto-handover  |

## CLI Options

```
python -m drone_agent --drone-id=DRONE_ID [OPTIONS]

Required:
  --drone-id=ID          Drone identifier (e.g. drone_1, drone_2)

Optional:
  --reset                Reset mission state before starting
  --handover-after=N     Request handover after completing segment N
  --handover-to=ID       Target drone for handover (default: drone_2)
  --handover-reason=R    Reason: low_battery | operator_request
```

## How Handover Works

1. `drone_1` executes segments and saves checkpoints to the backend
2. When handover is triggered (CLI flag, low battery, or operator command):
   - `drone_1` saves a final checkpoint
   - `drone_1` calls `POST /mission/handover/request`
   - `drone_1` lands and returns to base
3. `drone_2` starts, reads mission state, sees pending handover
4. `drone_2` calls `POST /mission/handover/accept`
5. `drone_2` skips completed segments, resumes from the checkpoint
6. `drone_2` completes remaining segments and finishes the mission

## How Crash Recovery Works

1. `drone_1` sends heartbeats every 5s, renewing its lease
2. If `drone_1` crashes/disconnects, heartbeats stop
3. After the lease expires (15s default), the backend considers `drone_1` gone
4. `drone_2` starts, calls `POST /mission/start`
5. Backend sees expired lease, allows `drone_2` to take over
6. `drone_2` continues from the last checkpoint
