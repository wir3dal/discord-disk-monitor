FROM python:3.12-slim

LABEL org.opencontainers.image.title="discord-disk-monitor" \
      org.opencontainers.image.description="Posts disk usage to a persistent Discord message" \
      org.opencontainers.image.source="https://github.com/wir3dal/discord-disk-monitor" \
      net.unraid.docker.icon="https://raw.githubusercontent.com/wir3dal/discord-disk-monitor/main/unraid/icon.png"

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    CONFIG_PATH=/config/config.yml \
    STATE_PATH=/config/state.json \
    DRIVES_ROOT=/drives

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app/ .

VOLUME ["/config"]
CMD ["python", "main.py"]
