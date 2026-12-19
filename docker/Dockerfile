# Trade Blackbox in Docker (D71): one image for the recorder, the website and each release of the code (D82), and a
# small image, `keeper`, for the supervisor of API keys. Built by docker/setup.sh and docker/update.sh from the
# repository root:
#   docker compose -f docker/compose.yaml build
# Python 3.12 comes with the image, so the server needs only Docker.

# ---- keeper: the supervisor's container. It holds no code of its own: the supervisor and every worker run a release
# from the volume /releases, so an update leaves this container, and the recording in it, running. Its base is pinned
# by digest, so `build --pull` does not change it; a new digest or a change to keeper.sh is a planned restart of all
# workers (docs/docker.md, section 5).
FROM python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64 AS keeper
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1
COPY --chmod=0755 docker/keeper.sh /usr/local/bin/blackbox-keeper
WORKDIR /
ENTRYPOINT ["/usr/local/bin/blackbox-keeper"]

# ---- program: the website, the recorder, and the release copied into /releases by the service `release`
FROM python:3.12-slim-bookworm AS program

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONPATH=/opt/release

# Fixed ids: the folders on the host are owned by these numbers (docker/setup.sh).
# blackbox (10001): the recorder and the website. blackbox-keys (10002, group blackbox): owner of the keys folder.
RUN groupadd --system --gid 10001 blackbox \
    && useradd --system --uid 10001 --gid 10001 --no-create-home --home-dir /data --shell /usr/sbin/nologin blackbox \
    && useradd --system --uid 10002 --gid 10001 --no-create-home --home-dir /keys --shell /usr/sbin/nologin blackbox-keys \
    && install -d -o 10001 -g 10001 -m 0750 /data \
    && install -d -o 10002 -g 10001 -m 0700 /keys \
    && install -d -o 10002 -g 10001 -m 0750 /run/blackbox-keys

# The code goes into one folder, /opt/release, named by its version and a hash of its files: the release (D82).
COPY python /src/python
COPY docker/release.py /opt/release-tools/release.py
# The packages are the locked versions, each file checked against its hash (D106).
RUN pip install --require-hashes -r /src/python/requirements/setup.txt \
    && pip install --no-compile --target /opt/release --require-hashes -r /src/python/requirements/server.txt \
    && pip install --no-compile --target /opt/release --no-deps --no-build-isolation /src/python \
    && pip uninstall -y setuptools && rm -rf /src \
    && printf '#!/bin/sh\nexec python -m blackbox "$@"\n' > /usr/local/bin/blackbox && chmod 0755 /usr/local/bin/blackbox \
    && python /opt/release-tools/release.py name /opt/release \
    && python -m compileall -q --invalidation-mode unchecked-hash /opt/release \
    && blackbox self-test
COPY alerts.example.toml /opt/blackbox/alerts.example.toml
COPY --chmod=0755 docker/entrypoint.sh /usr/local/bin/blackbox-entrypoint

USER 10001:10001
WORKDIR /data
ENTRYPOINT ["/usr/local/bin/blackbox-entrypoint"]
CMD ["blackbox", "--help"]
