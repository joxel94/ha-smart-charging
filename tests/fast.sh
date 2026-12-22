#!/bin/sh
# Independent test parts side by side, short output; exit code 1 on any failure
cd "$(dirname "$0")/.." || exit 1
tests/run.sh true || exit 1
OUT=$(mktemp -d); PIDS=""
start() { name=$1; shift; ( "$@" > "$OUT/$name" 2>&1; echo $? > "$OUT/$name.rc" ) & PIDS="$PIDS $!"; }
for part in ${PARTS:-tests/unit/test_parts.py tests/unit/test_engine.py tests/integration}; do
  start "$(basename "$part")" tests/run.sh pytest -q -n 3 -p no:cacheprovider --tb=short "$part"
done
start ruff tests/run.sh ruff check --no-cache --output-format concise custom_components tests
start mypy tests/run.sh mypy --cache-dir=/tmp/mypy custom_components
wait $PIDS
FAILED=0
for rc in "$OUT"/*.rc; do
  name=$(basename "$rc" .rc); code=$(cat "$rc")
  echo "== $name: exit $code"
  if [ "$code" -ne 0 ]; then FAILED=1; tail -n "${LINES_MAX:-70}" "$OUT/$name" | cut -c1-240; else tail -n 1 "$OUT/$name"; fi
done
exit $FAILED
