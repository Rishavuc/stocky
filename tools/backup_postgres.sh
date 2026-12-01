#!/usr/bin/env bash
# Back up the StockVista PostgreSQL database to backups/ using pg_dump.
#
# Usage:
#   DATABASE_URL='postgresql://user:pass@host:5432/db' tools/backup_postgres.sh
#
# Use the Render "External Database URL" when running from your own machine.
# The URL is never printed.
set -euo pipefail

if [[ -z "${DATABASE_URL:-}" ]]; then
  echo "error: DATABASE_URL is not set" >&2
  exit 1
fi

if ! command -v pg_dump >/dev/null 2>&1; then
  echo "error: pg_dump not found. Install the PostgreSQL client tools (e.g. 'brew install libpq')." >&2
  exit 1
fi

# SQLAlchemy-style URLs (postgresql+asyncpg://) are not understood by pg_dump.
db_url="${DATABASE_URL/postgresql+asyncpg:\/\//postgresql://}"
db_url="${db_url/postgres+asyncpg:\/\//postgresql://}"

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
backup_dir="${repo_root}/backups"
mkdir -p "$backup_dir"

outfile="${backup_dir}/stockvista-$(date +%Y%m%d-%H%M%S).dump"

echo "Writing backup to ${outfile}"
pg_dump --format=custom --no-owner --no-acl --file="$outfile" "$db_url"

size="$(du -h "$outfile" | cut -f1)"
echo "Done. Size: ${size}"
echo
echo "To restore into a new database, set NEW_DATABASE_URL and run:"
echo "  pg_restore --no-owner --no-acl --clean --if-exists --dbname=\"\$NEW_DATABASE_URL\" \"${outfile}\""
