# Trade Blackbox in Docker (D71): one image for the recorder, the website and the supervisor of API keys.
# Built by docker/setup.sh and docker/update.sh from the repository root:
#   docker compose -f docker/compose.yaml build
# Python 3.12 comes with the image, so the server needs only Docker.
FROM python:3.12-slim-bookworm

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# Fixed ids: the folders on the host are owned by these numbers (docker/setup.sh).
# blackbox (10001): the recorder and the website. blackbox-keys (10002, group blackbox): the supervisor.
RUN groupadd --system --gid 10001 blackbox \
    && useradd --system --uid 10001 --gid 10001 --no-create-home --home-dir /data --shell /usr/sbin/nologin blackbox \
    && useradd --system --uid 10002 --gid 10001 --no-create-home --home-dir /keys --shell /usr/sbin/nologin blackbox-keys \
    && install -d -o 10001 -g 10001 -m 0750 /data \
    && install -d -o 10002 -g 10001 -m 0700 /keys \
    && install -d -o 10002 -g 10001 -m 0750 /run/blackbox-keys

COPY python /src/python
RUN pip install "/src/python[server]" && rm -rf /src && blackbox self-test
COPY alerts.example.toml /opt/blackbox/alerts.example.toml
COPY --chmod=0755 docker/entrypoint.sh /usr/local/bin/blackbox-entrypoint

USER 10001:10001
WORKDIR /data
ENTRYPOINT ["/usr/local/bin/blackbox-entrypoint"]
CMD ["blackbox", "--help"]
