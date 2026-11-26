#!/bin/sh
# The store's backups, for compose.yaml's `backup` service: a pg_dump (custom format) into /backups every
# BACKUP_INTERVAL_SECONDS (default a day), keeping BACKUP_KEEP_DAYS days (default 14). A dump is written to a
# .part file and renamed when complete, so a file named weathertop-*.dump is always whole. Restoring:
# docs/deployment.md.
set -eu
interval=${BACKUP_INTERVAL_SECONDS:-86400}
keep=${BACKUP_KEEP_DAYS:-14}
export PGHOST=postgres PGUSER=weathertop PGDATABASE=weathertop PGPASSWORD="$POSTGRES_PASSWORD"
while true; do
  until pg_isready -q; do sleep 5; done
  file=/backups/weathertop-$(date -u +%Y%m%dT%H%M%SZ).dump
  if pg_dump --format=custom --file="$file.part"; then
    mv "$file.part" "$file"
    echo "backup: wrote $file ($(du -h "$file" | cut -f1))"
  else
    rm -f "$file.part"
    echo "backup: pg_dump failed" >&2
  fi
  find /backups -name 'weathertop-*.dump' -mtime +"$keep" -delete
  sleep "$interval"
done
