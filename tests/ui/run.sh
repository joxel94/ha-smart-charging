#!/bin/sh
# Browser tests against the Docker instance. Its own data (plans, settings, inputs) is
# saved before and put back afterwards, also after a failure. Usage: run.sh ui.mjs|e2e.mjs [part]
cd "$(dirname "$0")/../.." || exit 1
C=ha-smart-charging-test; S=docker/config/.storage; B=docker/config/.storage-before-tests
ready() {
  for _ in $(seq 60); do
    docker exec $C python3 -c "import urllib.request as u; u.urlopen('http://127.0.0.1:8123/manifest.json')" 2>/dev/null && sleep 6 && return
    sleep 1
  done
  echo "Home Assistant did not start"; return 1
}
[ -e "$B" ] && { echo "$B exists: an earlier run was interrupted. Restore it first."; exit 1; }
# Stopping during a phase change would lock the instance, as it does with real hardware
idle() {
  docker exec $C python3 -c "
import glob, json, sys
for f in glob.glob('/config/.storage/ha_smart_charging.*'):
    state = json.load(open(f))['data']['engine'].get('phase', {}).get('state', 'idle')
    sys.exit(state not in ('idle', 'fault_lockout'))"
}
if [ "$(docker inspect -f '{{.State.Running}}' $C)" = true ]; then
  ready || exit 1
  for _ in $(seq 60); do idle && break; sleep 2; done
  idle || { echo "a phase change is still running"; exit 1; }
fi
docker stop $C >/dev/null && cp -r "$S" "$B" || exit 1
restore() {
  docker stop $C >/dev/null
  rm -rf "$S" && mv "$B" "$S"
  docker start $C >/dev/null
}
trap restore EXIT
trap 'exit 1' INT TERM
docker start $C >/dev/null
START=$(date -u +%Y-%m-%dT%H:%M:%SZ)
ready && node "tests/ui/$@" || exit 1
if docker logs --since "$START" $C 2>&1 | grep -A40 "ERROR.*ha_smart_charging"; then
  echo "FAIL errors in the Home Assistant log"; exit 1
fi
