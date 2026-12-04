"""Admin-only: settings, intake keys, the erasure block list, the audit log,
system health and backups. Every change here is written to the audit log."""

from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy.orm import Session

from app.api.deps import require_admin
from app.core.config import settings
from app.core.logging_setup import recent_errors
from app.db.session import get_db
from app.models.ops import AuditEvent, IntakeKey
from app.models.org import Organization, User
from app.services import assignment, audit, backups, health, intake_keys, leads_service, privacy

router = APIRouter(tags=["admin"])

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


# ------------------------------------------------------------------ settings
class SettingsOut(BaseModel):
    organization_name: str
    promote_threshold: float
    promote_threshold_default: float
    promote_threshold_overridden: bool
    #: Read-only here: set by whoever deploys the app (CRM_ADMIN_EMAILS).
    admin_emails: list[str]
    auth_mode: str
    legacy_intake_token_set: bool
    intake_rate_per_minute: int
    audit_retention_days: int
    blocked_identifiers: int
    version: str


class SettingsUpdate(BaseModel):
    organization_name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)] | None = None
    #: null clears the override (back to PROMOTE_THRESHOLD).
    promote_threshold: Annotated[float, Field(ge=0, le=100)] | None = None
    reset_promote_threshold: bool = False


def _settings(db: Session, org: Organization) -> SettingsOut:
    return SettingsOut(
        organization_name=org.name,
        promote_threshold=leads_service.promote_threshold(db, org.id),
        promote_threshold_default=settings.PROMOTE_THRESHOLD,
        promote_threshold_overridden=org.promote_threshold is not None,
        admin_emails=sorted(settings.admin_emails),
        auth_mode=settings.AUTH_MODE,
        legacy_intake_token_set=bool(settings.INTAKE_TOKEN),
        intake_rate_per_minute=settings.INTAKE_RATE_PER_MINUTE,
        audit_retention_days=settings.AUDIT_RETENTION_DAYS,
        blocked_identifiers=privacy.suppression_count(db, org.id),
        version=settings.APP_VERSION,
    )


@router.get("/settings", response_model=SettingsOut)
def get_settings(db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    return _settings(db, db.get(Organization, admin.organization_id))


@router.patch("/settings", response_model=SettingsOut)
def update_settings(payload: SettingsUpdate, db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    org = db.get(Organization, admin.organization_id)
    changes = {}
    if payload.organization_name is not None and payload.organization_name != org.name:
        changes["organization_name"] = {"from": org.name, "to": payload.organization_name}
        org.name = payload.organization_name
    if payload.reset_promote_threshold:
        if org.promote_threshold is not None:
            changes["promote_threshold"] = {"from": org.promote_threshold, "to": None}
            org.promote_threshold = None
    elif payload.promote_threshold is not None and payload.promote_threshold != org.promote_threshold:
        changes["promote_threshold"] = {"from": org.promote_threshold, "to": payload.promote_threshold}
        org.promote_threshold = payload.promote_threshold
    if changes:
        audit.record(db, org.id, "settings.update", actor=admin, target_type="settings",
                     summary="Changed " + ", ".join(k.replace("_", " ") for k in changes), detail=changes)
    db.commit()
    return _settings(db, org)


# ---------------------------------------------------------------- assignment
class PoolPerson(BaseModel):
    id: int
    name: str
    email: str | None
    is_active: bool
    in_pool: bool
    open_leads: int
    last_assigned_at: datetime | None


class AssignmentOut(BaseModel):
    auto_assign: bool
    people: list[PoolPerson]
    #: Open leads nobody owns: what "Distribute now" would hand out.
    unassigned_open: int


class AssignmentUpdate(BaseModel):
    auto_assign: bool | None = None
    #: The complete pool: everyone listed takes new leads, everyone else stops.
    pool: list[int] | None = Field(None, max_length=500)


def _assignment(db: Session, org: Organization) -> AssignmentOut:
    loads = assignment.open_loads(db, org.id)
    people = (db.query(User).filter(User.organization_id == org.id)
              .order_by(User.is_active.desc(), User.full_name, User.id).all())
    return AssignmentOut(
        auto_assign=org.auto_assign,
        people=[PoolPerson(id=u.id, name=u.label, email=u.email, is_active=u.is_active, in_pool=u.takes_new_leads,
                           open_leads=loads.get(u.id, 0), last_assigned_at=u.last_assigned_at) for u in people],
        unassigned_open=assignment.backlog_count(db, org.id),
    )


@router.get("/assignment", response_model=AssignmentOut)
def get_assignment(db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    return _assignment(db, db.get(Organization, admin.organization_id))


@router.patch("/assignment", response_model=AssignmentOut)
def update_assignment(payload: AssignmentUpdate, db: Session = Depends(get_db),
                      admin: User = Depends(require_admin)):
    """Switch automatic assignment on or off, and choose who takes new leads."""
    org = db.get(Organization, admin.organization_id)
    changes: dict = {}
    if payload.pool is not None:
        wanted = set(payload.pool)
        people = db.query(User).filter(User.organization_id == org.id).all()
        unknown = wanted - {u.id for u in people if u.is_active}
        if unknown:
            raise HTTPException(status_code=400, detail="pool: only active people can take new leads.")
        added = [u.id for u in people if u.id in wanted and not u.takes_new_leads]
        removed = [u.id for u in people if u.id not in wanted and u.takes_new_leads]
        for u in people:
            u.takes_new_leads = u.id in wanted
        if added or removed:
            changes["pool"] = {"added": added, "removed": removed}
    db.flush()  # the session does not autoflush: the check below must see the new pool
    if payload.auto_assign is not None and payload.auto_assign != org.auto_assign:
        if payload.auto_assign and not db.query(User).filter(
                User.organization_id == org.id, User.is_active.is_(True), User.takes_new_leads.is_(True)).count():
            db.rollback()
            raise HTTPException(status_code=400, detail="Choose at least one person to take new leads first.")
        changes["auto_assign"] = {"from": org.auto_assign, "to": payload.auto_assign}
        org.auto_assign = payload.auto_assign
    if changes:
        audit.record(db, org.id, "settings.assignment", actor=admin, target_type="settings",
                     summary="Changed automatic assignment", detail=changes, commit=False)
    db.commit()
    return _assignment(db, org)


@router.post("/assignment/distribute")
def distribute(db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    """Hand out every open unassigned lead to the pool, least-loaded first."""
    org_id = admin.organization_id
    if not assignment.pool(db, org_id):
        raise HTTPException(status_code=400, detail="Choose at least one person to take new leads first.")
    result = assignment.assign(db, org_id, assignment.backlog(db, org_id),
                               actor_label=f"{admin.label} (automatic)")
    audit.record(db, org_id, "lead.distribute", actor=admin, target_type="lead",
                 summary=f"Distributed {result['assigned']} unassigned lead(s)",
                 detail={"assigned": result["assigned"], "people": len(result["by_person"])}, commit=False)
    db.commit()
    return result


# --------------------------------------------------------------- intake keys
class IntakeKeyOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    prefix: str
    state: str
    created_at: datetime
    last_used_at: datetime | None
    use_count: int
    expires_at: datetime | None
    revoked_at: datetime | None


class IntakeKeyCreated(IntakeKeyOut):
    #: Shown once. Only a hash is stored.
    key: str


class KeyCreate(BaseModel):
    name: Name


class KeyRotate(BaseModel):
    #: How long the old key keeps working, so the sender can switch over.
    grace_hours: Annotated[float, Field(ge=0, le=168)] = 24


def _key(db: Session, key_id: int, admin: User) -> IntakeKey:
    key = db.get(IntakeKey, key_id)
    if key is None or key.organization_id != admin.organization_id:
        raise HTTPException(status_code=404, detail="Intake key not found.")
    return key


@router.get("/intake-keys", response_model=list[IntakeKeyOut])
def list_keys(db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    return (db.query(IntakeKey).filter(IntakeKey.organization_id == admin.organization_id)
            .order_by(IntakeKey.revoked_at.isnot(None), IntakeKey.created_at.desc()).all())


@router.post("/intake-keys", response_model=IntakeKeyCreated, status_code=201)
def create_key(payload: KeyCreate, db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    key, raw = intake_keys.create(db, admin.organization_id, payload.name, created_by_id=admin.id)
    audit.record(db, admin.organization_id, "intake_key.create", actor=admin, target_type="intake_key",
                 target_id=key.id, summary=f"Created intake key '{key.name}' ({key.prefix}…)", commit=False)
    db.commit()
    return IntakeKeyCreated(**IntakeKeyOut.model_validate(key).model_dump(), key=raw)


@router.post("/intake-keys/{key_id}/rotate", response_model=IntakeKeyCreated, status_code=201)
def rotate_key(key_id: int, payload: KeyRotate, db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    old = _key(db, key_id, admin)
    if not old.is_active():
        raise HTTPException(status_code=400, detail="That key is already revoked or expired; create a new one.")
    new, raw = intake_keys.rotate(db, old, grace_hours=payload.grace_hours, created_by_id=admin.id)
    audit.record(db, admin.organization_id, "intake_key.rotate", actor=admin, target_type="intake_key",
                 target_id=old.id, summary=f"Rotated intake key '{old.name}' ({old.prefix}… → {new.prefix}…)",
                 detail={"new_key_id": new.id, "grace_hours": payload.grace_hours}, commit=False)
    db.commit()
    return IntakeKeyCreated(**IntakeKeyOut.model_validate(new).model_dump(), key=raw)


@router.post("/intake-keys/{key_id}/revoke", response_model=IntakeKeyOut)
def revoke_key(key_id: int, db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    key = _key(db, key_id, admin)
    if key.revoked_at is None:
        intake_keys.revoke(key)
        audit.record(db, admin.organization_id, "intake_key.revoke", actor=admin, target_type="intake_key",
                     target_id=key.id, summary=f"Revoked intake key '{key.name}' ({key.prefix}…)", commit=False)
        db.commit()
    return key


# ------------------------------------------------------ erasure block list
class Identifiers(BaseModel):
    email: Annotated[str, StringConstraints(strip_whitespace=True, max_length=320)] = ""
    phone: Annotated[str, StringConstraints(strip_whitespace=True, max_length=60)] = ""
    handle: Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)] = ""
    platform: Annotated[str, StringConstraints(strip_whitespace=True, max_length=32)] = ""


@router.post("/privacy/blocklist/check")
def check_blocked(payload: Identifiers, db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    """Is this person on the erasure block list? Nothing is stored or logged."""
    ids = payload.model_dump()
    if not privacy.identifiers(**ids):
        raise HTTPException(status_code=400, detail="Give an email, a phone number, or a handle with its platform.")
    return {"blocked": privacy.is_suppressed(db, admin.organization_id, **ids)}


@router.post("/privacy/blocklist/lift")
def lift_block(payload: Identifiers, db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    """Let someone who was erased be added again (e.g. they came back and consented)."""
    ids = payload.model_dump()
    if not privacy.identifiers(**ids):
        raise HTTPException(status_code=400, detail="Give an email, a phone number, or a handle with its platform.")
    removed = privacy.lift(db, admin.organization_id, **ids)
    if removed:
        audit.record(db, admin.organization_id, "privacy.unblock", actor=admin, target_type="blocklist",
                     summary=f"Lifted {removed} blocked identifier(s)",
                     detail={"kinds": [k for k, _ in privacy.identifiers(**ids)]}, commit=False)
    db.commit()
    return {"removed": removed}


# ------------------------------------------------------------------- audit
class AuditOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    occurred_at: datetime
    actor_id: int | None
    actor_label: str
    action: str
    target_type: str
    target_id: int | None
    summary: str
    detail: dict
    ip: str
    request_id: str


class AuditPage(BaseModel):
    items: list[AuditOut]
    total: int
    limit: int
    offset: int


@router.get("/audit", response_model=AuditPage)
def list_audit(
    action: str | None = Query(None, max_length=64),
    actor_id: int | None = Query(None, ge=1),
    target_type: str | None = Query(None, max_length=32),
    target_id: int | None = Query(None, ge=1),
    since: datetime | None = None,
    until: datetime | None = None,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    query = audit.search(db, admin.organization_id, action=action, actor_id=actor_id,
                         target_type=target_type, target_id=target_id, since=since, until=until)
    return AuditPage(items=query.offset(offset).limit(limit).all(), total=query.count(), limit=limit, offset=offset)


@router.get("/audit/actions", response_model=list[str])
def audit_actions(db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    rows = (db.query(AuditEvent.action).filter(AuditEvent.organization_id == admin.organization_id)
            .distinct().all())
    return sorted(r[0] for r in rows)


# ------------------------------------------------------------------ system
@router.get("/system")
def system(admin: User = Depends(require_admin)):
    """Readiness checks and the most recent errors, for the System page."""
    return {**health.readiness(), "recent_errors": recent_errors()}


# ----------------------------------------------------------------- backups
def _need_backups() -> None:
    if not backups.available():
        raise HTTPException(status_code=409, detail="Backups are not available here: they run in the "
                            "Docker stack's backup service.")


@router.get("/backups")
def backup_status(admin: User = Depends(require_admin)):
    return backups.status()


@router.post("/backups/run", status_code=202)
def run_backup(db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    _need_backups()
    backups.request_backup(admin.label)
    audit.record(db, admin.organization_id, "backup.request", actor=admin, target_type="backup",
                 summary="Asked for a backup now")
    return {"queued": True}


@router.get("/backups/download")
def download_backup(name: str = Query(..., max_length=200), db: Session = Depends(get_db),
                    admin: User = Depends(require_admin)):
    _need_backups()
    path = backups.resolve(name)
    if path is None:
        raise HTTPException(status_code=404, detail="No such backup.")
    audit.record(db, admin.organization_id, "backup.download", actor=admin, target_type="backup",
                 summary=f"Downloaded backup {name}", detail={"file": name, "size": path.stat().st_size})
    return FileResponse(path, media_type="application/octet-stream", filename=path.name)


@router.post("/backups/upload", status_code=201)
def upload_backup(file: UploadFile = File(...), db: Session = Depends(get_db),
                  admin: User = Depends(require_admin)):
    _need_backups()
    try:
        name, size = backups.save_upload(file.file, file.filename or "upload",
                                         settings.BACKUP_UPLOAD_MAX_MB * 1024 * 1024)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    audit.record(db, admin.organization_id, "backup.upload", actor=admin, target_type="backup",
                 summary=f"Uploaded backup {name}", detail={"file": name, "size": size})
    return {"name": name, "size": size}


class RestoreRequest(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)]
    #: Must be the word RESTORE: this replaces every lead with the backup's.
    confirm: Literal["RESTORE"]


@router.post("/backups/restore", status_code=202)
def restore_backup(payload: RestoreRequest, db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    _need_backups()
    if backups.resolve(payload.name) is None:
        raise HTTPException(status_code=404, detail="No such backup.")
    # Recorded before the restore runs: the restored database will not contain
    # this event, but the log line and the result file will.
    audit.record(db, admin.organization_id, "backup.restore", actor=admin, target_type="backup",
                 summary=f"Asked to restore {payload.name}", detail={"file": payload.name})
    backups.request_restore(payload.name, admin.label)
    return {"queued": True}
