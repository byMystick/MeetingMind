#!/usr/bin/env bash
set -euo pipefail

backup_root="${1:-backups}"
timestamp="$(date -u +%Y%m%dT%H%M%SZ)"
backup_dir="${backup_root%/}/${timestamp}"

mkdir -p "$backup_dir"
backup_dir="$(cd "$backup_dir" && pwd)"

docker compose exec -T postgres \
  pg_dump -U meetingmind -d meetingmind --format=custom > "$backup_dir/database.dump"
docker compose exec -T api \
  tar -czf - -C /data . > "$backup_dir/media.tar.gz"

(
  cd "$backup_dir"
  shasum -a 256 database.dump media.tar.gz > checksums.txt
)

printf 'Backup created: %s\n' "$backup_dir"
