#!/usr/bin/env bash
set -Eeuo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"

if [ ! -f "$ROOT/.env" ]; then
    echo "ERROR: Root .env not found"
    exit 1
fi

echo "=== VALIDATING API 2 CONFIGURATION ==="

sudo docker compose \
    --env-file "$ROOT/.env" \
    -p risk-engine-ha \
    -f "$ROOT/deploy/ha/compose.yml" \
    config -q

echo "=== UPDATING API 2 ==="

sudo docker compose \
    --env-file "$ROOT/.env" \
    -p risk-engine-ha \
    -f "$ROOT/deploy/ha/compose.yml" \
    up -d --no-deps --no-build --force-recreate api-replica

echo "=== API 2 UPDATED ==="
