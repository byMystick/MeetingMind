#!/usr/bin/env bash
set -euo pipefail

backup_dir="${1:?Usage: MM_RESTORE_CONFIRM=meetingmind-restore scripts/restore.sh BACKUP_DIR}"
if [[ "${MM_RESTORE_CONFIRM:-}" != "meetingmind-restore" ]]; then
  printf 'Restore replaces the current database and media. Set MM_RESTORE_CONFIRM=meetingmind-restore to continue.\n' >&2
  exit 2
fi

backup_dir="$(cd "$backup_dir" && pwd)"
for required in database.dump media.tar.gz checksums.txt; do
  [[ -f "$backup_dir/$required" ]] || {
    printf 'Missing backup file: %s\n' "$required" >&2
    exit 2
  }
done
(
  cd "$backup_dir"
  shasum -a 256 -c checksums.txt
)

restart_services() {
  docker compose up -d api worker >/dev/null
}

destructive_restore_started=0
handle_restore_failure() {
  exit_code=$?
  if [[ $exit_code -eq 0 ]]; then
    return
  fi
  if [[ $destructive_restore_started -eq 0 ]]; then
    printf 'Restore stopped before replacing data; restarting the existing services.\n' >&2
    restart_services || true
  else
    printf 'Restore failed after data replacement began. API and worker remain stopped.\n' >&2
    printf 'Fix the cause and repeat the restore from the same verified backup.\n' >&2
  fi
}
trap handle_restore_failure EXIT

docker compose stop worker api
docker compose up -d --wait postgres redis
destructive_restore_started=1
docker compose exec -T postgres \
  psql -U meetingmind -d meetingmind -v ON_ERROR_STOP=1 \
  -c 'DROP SCHEMA public CASCADE; CREATE SCHEMA public;'
docker compose exec -T postgres \
  pg_restore -U meetingmind -d meetingmind --no-owner --no-privileges < "$backup_dir/database.dump"
docker compose run --rm --no-deps -T api \
  sh -c 'find /data -mindepth 1 -maxdepth 1 -exec rm -rf -- {} +'
docker compose run --rm --no-deps -T api \
  tar -xzf - -C /data < "$backup_dir/media.tar.gz"

trap - EXIT
restart_services
printf 'Restore completed from: %s\n' "$backup_dir"
