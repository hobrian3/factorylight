#!/bin/sh
# Build from a trusted checkout only. Do not install the inspected revision.
set -eu
cd "$(dirname "$0")/.."
context=$(mktemp -d)
trap 'rm -rf "$context"' EXIT
host=unix:///var/run/docker.sock
docker --host="$host" image inspect software-factory-python:local >/dev/null
uv build --offline --wheel --out-dir "$context"
docker --host="$host" build --pull=false --network=none -t software-factory-examples:local -f - "$context" <<'DOCKER'
FROM software-factory-python:local
COPY *.whl /tmp/
RUN python -m pip install --no-index --no-deps /tmp/*.whl && rm /tmp/*.whl
DOCKER
