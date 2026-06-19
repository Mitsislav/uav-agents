FROM python:3.11-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY drone_agent/ drone_agent/

# Default environment — override at runtime
ENV BACKEND_URL=http://mission-service:8000
ENV PX4_ADDRESS=udp://:14540
ENV HEARTBEAT_SEC=5

ENTRYPOINT ["python", "-m", "drone_agent"]
# Pass CLI args via CMD or docker run:
#   docker run uav-agent --drone-id=drone_1 --reset
