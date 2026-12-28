#!/usr/bin/env bash
# Daily database dump, kept 14 days, each one proven by restoring it into a throwaway database.
# This is on the same disk: it covers mistakes, not the loss of the server. watchdog.sh alerts if it stops.
set -euo pipefail
dir=/opt/rasd-backups
mkdir -p "$dir"
chmod 700 "$dir"
cd /opt/rasd
set -a
. ./.env
set +a
file="$dir/rasd-$(date +%F).dump"
pg() { docker compose exec -T postgres "$@"; }
pg pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc > "$file.tmp"
pg dropdb -U "$POSTGRES_USER" --if-exists restore_check
pg createdb -U "$POSTGRES_USER" restore_check
pg pg_restore -U "$POSTGRES_USER" -d restore_check --no-owner --exit-on-error < "$file.tmp"
tables="$(pg psql -U "$POSTGRES_USER" -d restore_check -tAc \
  "select count(*) from information_schema.tables where table_schema = 'public'")"
pg dropdb -U "$POSTGRES_USER" restore_check
test "$tables" -gt 0
mv "$file.tmp" "$file"
find "$dir" -name 'rasd-*.dump' -mtime +14 -delete
echo "$(date -Is) ok $(du -h "$file" | cut -f1) $tables tables restored"
