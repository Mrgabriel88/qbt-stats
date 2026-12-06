# qbt-stats: qBittorrent statistics dashboard. Only the Python standard library is needed.
FROM python:3.13-slim

ENV PYTHONUNBUFFERED=1 \
    QBT_STATS_DIR=/data \
    QBT_STATS_PORT=8899 \
    QBT_STATS_NOTIFY=0 \
    QBT_URL=http://host.docker.internal:8080

RUN apt-get update && apt-get install -y --no-install-recommends tzdata \
 && rm -rf /var/lib/apt/lists/* \
 && useradd --uid 1000 --create-home qbtstats && mkdir /data && chown qbtstats /data
WORKDIR /app
COPY qbt_stats.py dashboard.html world.json ./
COPY qbtstats ./qbtstats
COPY static ./static

USER qbtstats
VOLUME /data
EXPOSE 8899
HEALTHCHECK --interval=60s --timeout=5s --start-period=30s \
  CMD python -c "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ[\"QBT_STATS_PORT\"]}/', timeout=4)"
CMD ["python", "qbt_stats.py"]
