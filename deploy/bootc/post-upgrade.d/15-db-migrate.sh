#!/bin/bash
# Run Alembic database migrations if schema has changed.
set -euo pipefail

log() { echo "db-migrate: $*"; }

ROLE="${ARBITER_ROLE:-}"
if [[ "$ROLE" != "hub" && "$ROLE" != "server" ]]; then
    log "Role=$ROLE — no database to migrate, skipping"
    exit 0
fi

STAMP="/var/lib/arbiter-hub/.alembic-revision"

# Get current revision from DB
CURRENT=$(podman exec arbiter-hub-api python3 -c "
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from sqlalchemy import create_engine
import os
engine = create_engine(os.environ.get('ARBITER_DATABASE_URL', ''))
with engine.connect() as conn:
    ctx = MigrationContext.configure(conn)
    print(ctx.get_current_revision() or 'none')
" 2>/dev/null || echo "unknown")

if [[ -f "$STAMP" ]] && [[ "$(cat "$STAMP")" == "$CURRENT" ]]; then
    log "Schema unchanged (revision: $CURRENT)"
    exit 0
fi

log "Running Alembic upgrade (current: $CURRENT)..."
if podman exec arbiter-hub-api alembic -c /app/alembic.ini upgrade head 2>&1 | while IFS= read -r line; do log "  $line"; done; then
    NEW=$(podman exec arbiter-hub-api python3 -c "
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from sqlalchemy import create_engine
import os
engine = create_engine(os.environ.get('ARBITER_DATABASE_URL', ''))
with engine.connect() as conn:
    ctx = MigrationContext.configure(conn)
    print(ctx.get_current_revision() or 'none')
" 2>/dev/null || echo "unknown")
    mkdir -p "$(dirname "$STAMP")"
    echo "$NEW" > "$STAMP"
    log "Migration complete (revision: $NEW)"
else
    log "WARNING: Alembic upgrade failed — check container logs"
fi
