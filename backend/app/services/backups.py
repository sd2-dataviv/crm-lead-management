"""Backups, as seen from the API.

The `backup` service (backup/backup.sh) does the work: it runs pg_dump on a
schedule into the shared `crm-backups` volume and performs restores. The API
cannot run pg_dump itself (no Postgres tools in its image, and the versions
must match the server), so the two talk through files in that volume:

  /backups/crm-<UTC time>.dump        scheduled and on-demand backups
  /backups/pre-restore-<time>.dump    taken automatically before every restore
  /backups/uploads/<name>.dump        dumps an admin uploaded, to restore from
  /backups/requests/backup-now        ask for a backup now
  /backups/requests/restore.json      ask for a restore {"file": ..., "requested_by": ...}
  /backups/status/last-backup.json    result of the last backup
  /backups/status/restore-result.json result of the last restore
  /backups/status/heartbeat           touched every loop; the service is alive

On WorkflowHub the app owner has no shell, so this is how backups get off the
server (download) and back on (upload + restore).
"""

from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path

from app.core.config import settings

#: Only names the backup service itself produces or the API accepted.
NAME_RE = re.compile(r"^(?:uploads/)?[A-Za-z0-9][A-Za-z0-9._-]{0,120}\.dump$")
HEARTBEAT_STALE_SECONDS = 180


def root() -> Path:
    return Path(settings.BACKUP_DIR)


def available() -> bool:
    """True when the backups volume is mounted (Docker stack with the backup service)."""
    return (root() / "status").is_dir()


def _read_json(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _mtime(path: Path) -> datetime | None:
    try:
        return datetime.fromtimestamp(path.stat().st_mtime, timezone.utc)
    except OSError:
        return None


def resolve(name: str) -> Path | None:
    """The file for a backup name, or None if the name is not one of ours."""
    if not NAME_RE.match(name or ""):
        return None
    path = (root() / name).resolve()
    base = root().resolve()
    if base not in path.parents or not path.is_file():
        return None
    return path


def _kind(name: str) -> str:
    if name.startswith("uploads/"):
        return "uploaded"
    if name.startswith("pre-restore-"):
        return "pre-restore"
    return "scheduled"


def files() -> list[dict]:
    out = []
    for path in list(root().glob("*.dump")) + list((root() / "uploads").glob("*.dump")):
        name = path.relative_to(root()).as_posix()
        if not NAME_RE.match(name):
            continue
        stat = path.stat()
        out.append({
            "name": name,
            "kind": _kind(name),
            "size": stat.st_size,
            "created_at": datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat(),
        })
    return sorted(out, key=lambda f: f["created_at"], reverse=True)


def status() -> dict:
    if not available():
        return {"available": False,
                "reason": "Backups run in the Docker stack's backup service; it is not attached here."}
    base = root()
    beat = _mtime(base / "status" / "heartbeat")
    alive = beat is not None and (datetime.now(timezone.utc) - beat).total_seconds() < HEARTBEAT_STALE_SECONDS
    last = _read_json(base / "status" / "last-backup.json")
    restore = _read_json(base / "status" / "restore-result.json")
    pending = {
        "backup": (base / "requests" / "backup-now").exists(),
        "restore": _read_json(base / "requests" / "restore.json"),
    }
    overdue = False
    if last and last.get("ok") and last.get("finished_at"):
        try:
            finished = datetime.fromisoformat(last["finished_at"].replace("Z", "+00:00"))
            overdue = (datetime.now(timezone.utc) - finished).total_seconds() > settings.BACKUP_INTERVAL_HOURS * 3600 * 2
        except ValueError:
            pass
    return {
        "available": True,
        "service_alive": alive,
        "heartbeat_at": beat.isoformat() if beat else None,
        "interval_hours": settings.BACKUP_INTERVAL_HOURS,
        "keep": settings.BACKUP_KEEP,
        "last_backup": last,
        "overdue": overdue or (last is not None and not last.get("ok", False)),
        "last_restore": restore,
        "pending": pending,
        "files": files(),
    }


def _write_request(name: str, content: str) -> None:
    requests = root() / "requests"
    requests.mkdir(parents=True, exist_ok=True)
    tmp = requests / f".{name}.tmp"
    tmp.write_text(content, encoding="utf-8")
    os.replace(tmp, requests / name)  # atomic: the service never sees half a request


def request_backup(requested_by: str) -> None:
    _write_request("backup-now", requested_by)


def request_restore(name: str, requested_by: str) -> None:
    _write_request("restore.json", json.dumps({
        "file": name, "requested_by": requested_by,
        "requested_at": datetime.now(timezone.utc).isoformat(),
    }))


def save_upload(stream, filename_hint: str, max_bytes: int) -> tuple[str, int]:
    """Store an uploaded dump under uploads/. Returns (name, size). Raises ValueError."""
    uploads = root() / "uploads"
    uploads.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    stem = re.sub(r"[^A-Za-z0-9._-]", "-", Path(filename_hint or "upload").stem)[:60].strip(".-") or "upload"
    name = f"uploads/{stamp}-{stem}.dump"
    target = root() / name
    tmp = target.with_suffix(".part")
    size = 0
    with open(tmp, "wb") as out:
        first = True
        while chunk := stream.read(1024 * 1024):
            if first:
                # pg_dump's custom format starts with "PGDMP".
                if not chunk.startswith(b"PGDMP"):
                    out.close()
                    tmp.unlink(missing_ok=True)
                    raise ValueError("That is not a backup made by this app (expected a pg_dump custom-format file).")
                first = False
            size += len(chunk)
            if size > max_bytes:
                out.close()
                tmp.unlink(missing_ok=True)
                raise ValueError(f"That file is over the {max_bytes // (1024 * 1024)} MB upload limit.")
            out.write(chunk)
    if size == 0:
        tmp.unlink(missing_ok=True)
        raise ValueError("The file is empty.")
    os.replace(tmp, target)
    return name, size


def restore_result_stamp() -> float:
    """mtime of the restore result, so the API notices a finished restore."""
    try:
        return (root() / "status" / "restore-result.json").stat().st_mtime
    except OSError:
        return 0.0
