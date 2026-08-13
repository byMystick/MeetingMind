from __future__ import annotations

import hashlib
import os
import subprocess
from pathlib import Path


def make_backup(tmp_path: Path) -> Path:
    backup = tmp_path / "backup"
    backup.mkdir()
    files = {
        "database.dump": b"database",
        "media.tar.gz": b"media",
    }
    for name, content in files.items():
        (backup / name).write_bytes(content)
    checksums = "".join(
        f"{hashlib.sha256(content).hexdigest()}  {name}\n"
        for name, content in files.items()
    )
    (backup / "checksums.txt").write_text(checksums)
    return backup


def make_fake_docker(tmp_path: Path) -> tuple[Path, Path]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "docker.log"
    docker = bin_dir / "docker"
    docker.write_text(
        """#!/bin/sh
printf '%s\\n' "$*" >> "$DOCKER_LOG"
case "$*" in
  *"up -d --wait postgres redis"*)
    [ "${FAIL_STAGE:-}" = "wait" ] && exit 31
    ;;
  *"pg_restore"*)
    [ "${FAIL_STAGE:-}" = "restore" ] && exit 32
    ;;
esac
exit 0
"""
    )
    docker.chmod(0o755)
    return bin_dir, log


def run_restore(
    tmp_path: Path,
    *,
    fail_stage: str = "",
) -> tuple[subprocess.CompletedProcess[str], list[str]]:
    backup = make_backup(tmp_path)
    bin_dir, log = make_fake_docker(tmp_path)
    environment = {
        **os.environ,
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "DOCKER_LOG": str(log),
        "MM_RESTORE_CONFIRM": "meetingmind-restore",
        "FAIL_STAGE": fail_stage,
    }
    result = subprocess.run(
        ["bash", "scripts/restore.sh", str(backup)],
        capture_output=True,
        check=False,
        env=environment,
        text=True,
    )
    return result, log.read_text().splitlines()


def test_restore_waits_for_database_before_replacing_data(tmp_path: Path) -> None:
    result, calls = run_restore(tmp_path)

    assert result.returncode == 0
    wait_index = calls.index("compose up -d --wait postgres redis")
    drop_index = next(index for index, call in enumerate(calls) if "DROP SCHEMA" in call)
    assert wait_index < drop_index
    assert calls[-1] == "compose up -d api worker"


def test_restore_restarts_services_when_database_never_becomes_ready(tmp_path: Path) -> None:
    result, calls = run_restore(tmp_path, fail_stage="wait")

    assert result.returncode == 31
    assert "restarting the existing services" in result.stderr
    assert calls[-1] == "compose up -d api worker"
    assert not any("DROP SCHEMA" in call for call in calls)


def test_restore_leaves_services_stopped_after_destructive_failure(tmp_path: Path) -> None:
    result, calls = run_restore(tmp_path, fail_stage="restore")

    assert result.returncode == 32
    assert "API and worker remain stopped" in result.stderr
    assert any("DROP SCHEMA" in call for call in calls)
    assert calls[-1].startswith("compose exec -T postgres pg_restore")
