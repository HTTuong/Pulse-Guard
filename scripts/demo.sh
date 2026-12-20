#!/usr/bin/env bash
# One command for the whole demo (lesson 36/01):
#
#   ./scripts/demo.sh          build, start and seed: database, backend, dashboard, two beds
#   ./scripts/demo.sh test     the Python tests in a container
#   ./scripts/demo.sh down     stop everything and delete the data (database, credentials)
#
# On the first run it makes `.env` with random secrets. Fake data only; nothing leaves this machine.
set -euo pipefail
cd "$(dirname "$0")/.."

command -v docker >/dev/null || { echo "docker is not installed" >&2; exit 1; }
docker compose version >/dev/null 2>&1 || { echo "needs Docker Compose v2 (docker compose)" >&2; exit 1; }

secret() { head -c 64 /dev/urandom | base64 | tr -dc 'A-Za-z0-9' | head -c "$1"; }

# Writes KEY=value to .env unless the file has a non-empty KEY already.
ensure() {
  local key="$1" value="$2"
  if ! grep -Eq "^${key}=.+" .env 2>/dev/null; then
    sed -i.bak "/^${key}=/d" .env 2>/dev/null && rm -f .env.bak || true
    printf '%s=%s\n' "$key" "$value" >> .env
  fi
}

value() { grep -E "^$1=" .env | tail -n 1 | cut -d= -f2-; }

case "${1:-up}" in
  up)
    [ -f .env ] || { : > .env; chmod 600 .env; }
    ensure POSTGRES_PASSWORD "$(secret 24)"
    ensure PULSEGUARD_JWT_SECRET "$(secret 48)"
    ensure PULSEGUARD_DEMO_PASSWORD "$(secret 20)"
    # `up -d` starts a service only after the ones it needs are healthy (or, for `seed`, done),
    # so when it returns the ward is set up and the sensors are running.
    docker compose --profile demo up --build -d
    cat <<EOF

PulseGuard demo is running.

  Dashboard   http://localhost:8080
  API         http://localhost:8000/api/v1/health
  Log in as   nurse@example.com   (or admin@example.com, tech@example.com)
  Password    $(value PULSEGUARD_DEMO_PASSWORD)

  Bed 1: oxygen falls to 88 in the first minute (an alarm). Bed 2: pulse rises to 140.
  Both start again every 5 minutes.
  Logs        docker compose --profile demo logs -f monitor-1 sensor-po-1
  Stop        ./scripts/demo.sh down
EOF
    ;;
  test)
    docker compose --profile test run --rm --build tests
    ;;
  down)
    docker compose --profile demo --profile test down -v
    ;;
  *)
    echo "usage: $0 [up|test|down]" >&2
    exit 2
    ;;
esac
