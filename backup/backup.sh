#!/bin/sh
# CRM backup service: scheduled pg_dump, on-demand backups and restores.
#
# Talks to the API through files in /backups (see backend/app/services/backups.py).
# Every step prints one line, so WorkflowHub's Logs tab shows what happened.
#
# Manual use (local Docker):
#   docker compose exec backup backup.sh now
#   docker compose exec backup backup.sh restore crm-20261204T020000Z.dump
set -eu

DIR=/backups
INTERVAL_HOURS="${BACKUP_INTERVAL_HOURS:-24}"
KEEP="${BACKUP_KEEP:-14}"
KEEP_PRE_RESTORE=3
export PGHOST="${PGHOST:-db}" PGPORT="${PGPORT:-5432}"
export PGUSER="${POSTGRES_USER:-crm}" PGPASSWORD="${POSTGRES_PASSWORD:-}" PGDATABASE="${POSTGRES_DB:-crm}"

# Logs go to stderr: stdout carries only the file name a backup produced.
log() { echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) backup: $*" >&2; }
now() { date -u +%Y-%m-%dT%H:%M:%SZ; }
stamp() { date -u +%Y%m%dT%H%M%SZ; }

setup() {
  mkdir -p "$DIR/requests" "$DIR/uploads" "$DIR/status"
  # The API runs as a different user and writes requests and uploads.
  chmod 0777 "$DIR/requests" "$DIR/uploads"
  chmod 0755 "$DIR" "$DIR/status"
}

json_escape() { printf '%s' "$1" | tr '\n\r\t' '   ' | sed 's/\\/\\\\/g; s/"/\\"/g'; }

write_status() {  # file ok message [name] [size]
  tmp="$DIR/status/.$1.tmp"
  printf '{"ok": %s, "finished_at": "%s", "message": "%s", "file": "%s", "size": %s}\n' \
    "$2" "$(now)" "$(json_escape "$3")" "${4:-}" "${5:-0}" > "$tmp"
  chmod 0644 "$tmp"
  mv "$tmp" "$DIR/status/$1"
}

prune() {  # pattern keep
  ls -1t $DIR/$1 2>/dev/null | tail -n +"$(( $2 + 1 ))" | while read -r old; do
    rm -f "$old" && log "pruned $(basename "$old")"
  done
}

backup() {  # prefix -> prints the file name
  name="$1-$(stamp).dump"
  tmp="$DIR/.$name.part"
  if pg_dump --format=custom --no-owner --no-privileges --file="$tmp" 2>"$DIR/status/.err"; then
    chmod 0644 "$tmp"
    mv "$tmp" "$DIR/$name"
    size=$(wc -c < "$DIR/$name" | tr -d ' ')
    log "backup ok file=$name bytes=$size"
    [ "$1" = crm ] && write_status last-backup.json true "Backup completed." "$name" "$size"
    echo "$name"
    return 0
  fi
  err=$(head -c 400 "$DIR/status/.err")
  rm -f "$tmp"
  log "backup FAILED: $err"
  [ "$1" = crm ] && write_status last-backup.json false "Backup failed: $err"
  return 1
}

valid_name() {  # same rule as the API's NAME_RE
  echo "$1" | grep -Eq '^(uploads/)?[A-Za-z0-9][A-Za-z0-9._-]{0,120}\.dump$'
}

restore() {  # name requested_by
  name="$1"; who="${2:-unknown}"
  if ! valid_name "$name" || [ ! -f "$DIR/$name" ]; then
    log "restore REFUSED: no such backup '$name'"
    write_status restore-result.json false "No such backup: $name" "$name"
    return 1
  fi
  if ! pg_restore --list "$DIR/$name" >/dev/null 2>&1; then
    log "restore REFUSED: $name is not a readable pg_dump archive"
    write_status restore-result.json false "Not a readable backup file: $name" "$name"
    return 1
  fi
  log "restore starting file=$name requested_by=$who — taking a safety backup first"
  if ! safety=$(backup pre-restore); then
    write_status restore-result.json false "Restore not started: the safety backup failed." "$name"
    return 1
  fi
  # Replace the whole schema, not just the tables the backup knows about: a
  # backup from an older version lacks newer tables whose foreign keys would
  # block `pg_restore --clean`. psql runs it all as ONE transaction and stops at
  # the first error, so either the backup is fully restored or nothing changes.
  # (The API re-applies newer migrations afterwards.)
  if { echo "DROP SCHEMA public CASCADE; CREATE SCHEMA public;"
       pg_restore --no-owner --no-privileges --file=- "$DIR/$name"
     } | psql --quiet --no-psqlrc --set ON_ERROR_STOP=1 --single-transaction \
         --dbname="$PGDATABASE" >/dev/null 2>"$DIR/status/.err"; then
    log "restore ok file=$name safety_backup=$safety"
    write_status restore-result.json true "Restored $name. The state just before is saved as $safety." "$name"
  else
    err=$(head -c 400 "$DIR/status/.err")
    log "restore FAILED (database unchanged): $err"
    write_status restore-result.json false "Restore failed; the database was not changed. $err" "$name"
  fi
  prune 'pre-restore-*.dump' "$KEEP_PRE_RESTORE"
}

wait_for_db() {
  until pg_isready -q; do log "waiting for the database"; sleep 3; done
}

loop() {
  setup
  wait_for_db
  log "started interval_hours=$INTERVAL_HOURS keep=$KEEP"
  interval_s=$(awk "BEGIN { printf \"%d\", $INTERVAL_HOURS * 3600 }")
  last=$(stat -c %Y "$DIR/status/last-backup.json" 2>/dev/null || echo 0)
  while true; do
    touch "$DIR/status/heartbeat"
    if [ -f "$DIR/requests/restore.json" ]; then
      req=$(cat "$DIR/requests/restore.json"); rm -f "$DIR/requests/restore.json"
      file=$(echo "$req" | sed -n 's/.*"file": *"\([^"]*\)".*/\1/p')
      who=$(echo "$req" | sed -n 's/.*"requested_by": *"\([^"]*\)".*/\1/p')
      restore "$file" "$who" || true
    fi
    if [ -f "$DIR/requests/backup-now" ]; then
      who=$(head -c 200 "$DIR/requests/backup-now"); rm -f "$DIR/requests/backup-now"
      log "backup requested by $who"
      backup crm >/dev/null && last=$(date +%s) || true
      prune 'crm-*.dump' "$KEEP"
    elif [ $(( $(date +%s) - last )) -ge "$interval_s" ]; then
      backup crm >/dev/null || true
      last=$(date +%s)   # a failure waits for the next interval, not a tight retry loop
      prune 'crm-*.dump' "$KEEP"
    fi
    sleep 15
  done
}

case "${1:-loop}" in
  loop) loop ;;
  now) setup; wait_for_db; backup crm; prune 'crm-*.dump' "$KEEP" ;;
  restore) setup; wait_for_db; restore "${2:?usage: backup.sh restore <file>}" "shell" ;;
  *) echo "usage: backup.sh [loop|now|restore <file>]"; exit 2 ;;
esac
