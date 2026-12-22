#!/bin/sh
# Runs a command in a long-lived test container, default: all tests in parallel.
# Create the image first: docker build -t hasc-test -f docker/Dockerfile.test docker
cd "$(dirname "$0")/.." || exit 1
[ $# -eq 0 ] && set -- pytest -q -n 4 -p no:cacheprovider
ROOT=$(pwd -W 2>/dev/null || pwd)
export MSYS_NO_PATHCONV=1
docker inspect hasc-dev >/dev/null 2>&1 || docker run -d --name hasc-dev --init \
  -v "$ROOT:/work" -e PYTHONDONTWRITEBYTECODE=1 hasc-test sleep infinity >/dev/null
docker start hasc-dev >/dev/null
exec docker exec hasc-dev "$@"
