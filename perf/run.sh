#!/usr/bin/env bash
# One measured run on a fresh world (a sensor's seq numbers continue from the last run, P-14, so a
# second run on the same world would be refused). Usage:
#   perf/run.sh NAME BEDS MONITORS "LOCUST ARGS" [ENV=VALUE ...]
# Writes reports/perf/NAME_*.csv and reports/perf/NAME.txt (the summary) and stops the world.
set -u
name=$1; beds=$2; monitors=$3; args=$4; shift 4
dir=${PULSEGUARD_PERF_DIR:-/tmp/pulseguard-perf}
mkdir -p "$dir" reports/perf
rm -f "$dir/world.json"
python -m perf.world --beds "$beds" --monitors "$monitors" --out "$dir/world.json" >"$dir/world.log" 2>&1 &
world=$!
for _ in $(seq 1 180); do [ -f "$dir/world.json" ] && break; sleep 1; done
sleep 3
{
  echo "# $name: beds=$beds monitors=$monitors locust $args"
  echo "# cores=$(nproc) $(date -u +%FT%TZ)"
  env PULSEGUARD_PERF_WORLD="$dir/world.json" "$@" locust -f perf/locustfile.py --headless \
    --csv "reports/perf/$name" --only-summary $args 2>&1 | grep -v '^\['
} | tee "reports/perf/$name.txt"
kill -TERM "$world"; wait "$world" 2>/dev/null
grep '^stored:' "$dir/world.log" | tee -a "reports/perf/$name.txt"
exit 0
