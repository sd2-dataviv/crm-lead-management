"""The AI job queue and its worker.

Requests queue a job and return at once; the worker thread runs jobs one at a
time (the model server has one GPU) in priority order: someone waiting on
screen first, background scoring last. The browser polls the job.

- **Claiming** is a conditional UPDATE (queued -> running), so two API
  processes never run the same job.
- **Retries**: when the model server is unreachable the worker pauses
  (30 s, doubling to 5 min) instead of burning through the queue. A person's
  request then fails after 2 tries with a message; background scoring waits
  for the server, for up to a day. An unusable answer is retried once. A job
  stuck "running" after a crash is re-queued.
- **Reuse**: an identical call (same model, prompt version and input, by
  hash) reuses the earlier answer instead of asking the model again.
- **Limits**: AI_DAILY_JOB_LIMIT jobs per organisation per day, which an
  admin can lower. Automatic scoring stops at the limit; a person's request
  is refused with a message.
"""

from __future__ import annotations

import hashlib
import json
import logging
import threading
import time as _time
from datetime import datetime, time, timedelta

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.ai import llm
from app.ai.tasks import TASKS, Prompt, Skip
from app.core.config import settings
from app.db.base import utcnow
from app.db.session import SessionLocal
from app.models.ai import AIJob
from app.models.lead import Lead
from app.models.org import Organization, User

logger = logging.getLogger("crm.ai")

#: Higher runs first.
PRIORITY = {"ask": 30, "draft": 20, "summary": 20, "score_requested": 20, "themes": 10, "score": 0,
            "prospect_fit": -10}
MAX_ATTEMPTS_REQUESTED = 2
MAX_ATTEMPTS_BAD_OUTPUT = 2
MAX_ATTEMPTS_INTERRUPTED = 3
PAUSE_FIRST, PAUSE_MAX = 30, 300
#: Background jobs wait this long for an unreachable server, then fail.
BACKGROUND_PATIENCE = timedelta(days=1)
#: Finished jobs are deleted after this; a lead's score lives on the lead.
RETENTION_DAYS = 180

_wake = threading.Event()
#: The model server was unreachable: claim nothing until then (monotonic seconds).
_pause = {"until": 0.0, "seconds": 0}


class AIUnavailable(Exception):
    """AI is switched off, or the daily limit is reached. The message is shown."""


# ------------------------------------------------------------------- switches
def enabled(org: Organization | None) -> bool:
    return bool(settings.AI_ENABLED and org is not None and org.ai_enabled)


def daily_limit(org: Organization) -> int:
    return org.ai_daily_limit if org.ai_daily_limit is not None else settings.AI_DAILY_JOB_LIMIT


def _midnight() -> datetime:
    return datetime.combine(utcnow().date(), time.min)


def used_today(db: Session, organization_id: int) -> int:
    return int(db.query(func.count(AIJob.id)).filter(
        AIJob.organization_id == organization_id, AIJob.created_at >= _midnight(),
        AIJob.status != "skipped").scalar() or 0)


def queue_depth(db: Session, organization_id: int | None = None) -> int:
    q = db.query(func.count(AIJob.id)).filter(AIJob.status.in_(("queued", "running")))
    if organization_id is not None:
        q = q.filter(AIJob.organization_id == organization_id)
    return int(q.scalar() or 0)


# -------------------------------------------------------------------- enqueue
def enqueue(db: Session, org: Organization, kind: str, *, lead: Lead | None = None, params: dict | None = None,
            trigger: str = "requested", user: User | None = None, dedupe: bool = False) -> AIJob:
    """Queue one job and wake the worker. Raises AIUnavailable when switched off or over the limit."""
    if kind not in TASKS:
        raise ValueError(f"unknown AI job kind {kind!r}")
    if not enabled(org):
        raise AIUnavailable("The AI assistant is switched off.")
    if dedupe:
        waiting = db.query(AIJob).filter(AIJob.kind == kind, AIJob.lead_id == (lead.id if lead else None),
                                         AIJob.organization_id == org.id, AIJob.status == "queued").first()
        if waiting is not None:
            if trigger == "requested" and waiting.priority < PRIORITY.get(f"{kind}_requested", PRIORITY[kind]):
                waiting.priority, waiting.trigger = PRIORITY.get(f"{kind}_requested", PRIORITY[kind]), trigger
                db.commit()
            return waiting
    limit = daily_limit(org)
    if used_today(db, org.id) >= limit:
        raise AIUnavailable(f"Today's AI limit ({limit} jobs) is used up. It resets at midnight UTC; "
                            "an admin can raise it on the AI page.")
    priority = PRIORITY.get(f"{kind}_{trigger}", PRIORITY[kind])
    job = AIJob(organization_id=org.id, lead_id=lead.id if lead else None, kind=kind, status="queued",
                priority=priority, trigger=trigger, params=params or {},
                requested_by_id=user.id if user else None,
                requested_by_label=(user.label if user else "system"), run_after=utcnow())
    db.add(job)
    db.commit()
    _wake.set()
    return job


def auto_score(db: Session, organization_id: int, lead_ids: list[int], trigger: str) -> int:
    """Queue background scoring for these leads, if the organisation wants it.

    Skips leads whose score a person set, and stops quietly at the daily limit.
    Returns how many were queued.
    """
    org = db.get(Organization, organization_id)
    if not lead_ids or not enabled(org) or not org.ai_auto_score:
        return 0
    queued = 0
    for lead in db.query(Lead).filter(Lead.id.in_(lead_ids), Lead.organization_id == organization_id):
        if lead.score_source == "person":
            continue
        try:
            enqueue(db, org, "score", lead=lead, trigger=trigger, dedupe=True)
            queued += 1
        except AIUnavailable as exc:
            logger.info("auto-scoring stopped", extra={"fields": {"reason": str(exc)[:80], "left": len(lead_ids) - queued}})
            break
    return queued


def wake() -> None:
    _wake.set()


# ---------------------------------------------------------------------- run
def _claim(db: Session) -> AIJob | None:
    now = utcnow()
    while True:
        candidate = (db.query(AIJob.id).filter(AIJob.status == "queued", AIJob.run_after <= now)
                     .order_by(AIJob.priority.desc(), AIJob.id).first())
        if candidate is None:
            return None
        taken = (db.query(AIJob).filter(AIJob.id == candidate.id, AIJob.status == "queued")
                 .update({AIJob.status: "running", AIJob.started_at: now, AIJob.attempts: AIJob.attempts + 1},
                         synchronize_session=False))
        db.commit()
        if taken:
            return db.get(AIJob, candidate.id)


def _finish(db: Session, job: AIJob, status: str, error: str = "") -> None:
    job.status, job.error, job.finished_at = status, error[:500], utcnow()
    db.commit()


def _hash(model: str, version: str, prompt: Prompt) -> str:
    blob = json.dumps([model, version, prompt.system, prompt.user, prompt.schema], sort_keys=True, default=str)
    return hashlib.sha256(blob.encode()).hexdigest()


def _retry(db: Session, job: AIJob, error: str, max_attempts: int, delay: float) -> None:
    if job.attempts >= max_attempts:
        logger.warning("ai job failed", extra={"fields": {"job": job.id, "kind": job.kind, "error": error}})
        _finish(db, job, "failed", error)
        return
    job.status, job.error = "queued", error[:500]
    job.run_after = utcnow() + timedelta(seconds=delay)
    db.commit()


def paused() -> bool:
    return _time.monotonic() < _pause["until"]


def reset_pause() -> None:
    _pause["until"], _pause["seconds"] = 0.0, 0


def _server_down(db: Session, job: AIJob, error: str) -> None:
    """Pause the whole queue, and decide this job's fate."""
    _pause["seconds"] = min(PAUSE_MAX, max(PAUSE_FIRST, _pause["seconds"] * 2))
    _pause["until"] = _time.monotonic() + _pause["seconds"]
    logger.warning("ai server unavailable; pausing the queue",
                   extra={"fields": {"seconds": _pause["seconds"], "error": error}})
    if job.trigger == "requested":
        return _retry(db, job, error, MAX_ATTEMPTS_REQUESTED, 5)
    if utcnow() - job.created_at > BACKGROUND_PATIENCE:
        return _finish(db, job, "failed", error)
    job.attempts -= 1  # waiting for the server is not this job's fault
    _retry(db, job, error, 10**6, _pause["seconds"])


def run_job(db: Session, job: AIJob) -> None:
    """Run one claimed job to an end state (or back to the queue for a retry)."""
    task = TASKS[job.kind]
    org = db.get(Organization, job.organization_id)
    if not enabled(org):
        return _finish(db, job, "skipped", "The AI assistant was switched off.")
    try:
        prompt = task.prompt(db, job)
    except Skip as exc:
        return _finish(db, job, "skipped", str(exc))

    client = llm.client()
    job.model, job.prompt_version = client.model, task.version
    job.input_hash = _hash(client.model, task.version, prompt)
    if task.cacheable:
        earlier = (db.query(AIJob).filter(AIJob.organization_id == job.organization_id, AIJob.kind == job.kind,
                                          AIJob.input_hash == job.input_hash, AIJob.status == "done",
                                          AIJob.id != job.id)
                   .order_by(AIJob.id.desc()).first())
        if earlier is not None:
            output = dict(earlier.output)
            output["reused_from"] = earlier.id
            task.apply(db, job, output, prompt)
            job.output = output
            return _finish(db, job, "done")
    db.commit()  # no transaction stays open while the model thinks

    try:
        completion = client.complete(prompt.system, prompt.user, prompt.schema, max_tokens=prompt.max_tokens,
                                     temperature=prompt.temperature, context_tokens=prompt.context_tokens)
        output = task.parse(completion.data, prompt)
    except llm.LLMUnavailable as exc:
        return _server_down(db, job, str(exc))
    except llm.LLMBadOutput as exc:
        return _retry(db, job, str(exc), MAX_ATTEMPTS_BAD_OUTPUT, 0)

    _pause["seconds"] = 0
    if db.get(AIJob, job.id) is None:
        return  # the lead (and with it this job) was deleted meanwhile
    db.refresh(job)
    job.model = completion.model
    job.tokens_in, job.tokens_out, job.duration_ms = completion.tokens_in, completion.tokens_out, completion.ms
    try:
        task.apply(db, job, output, prompt)
    except Skip as exc:
        return _finish(db, job, "skipped", str(exc))
    job.output = output
    _finish(db, job, "done")
    logger.info("ai job done", extra={"fields": {"job": job.id, "kind": job.kind, "ms": completion.ms,
                                                 "tokens_in": completion.tokens_in, "tokens_out": completion.tokens_out}})


def run_pending(limit: int | None = None) -> int:
    """Run queued jobs until none are due (or `limit` ran). Returns how many ran."""
    ran = 0
    while (limit is None or ran < limit) and not paused():
        with SessionLocal() as db:
            job = _claim(db)
            if job is None:
                return ran
            try:
                run_job(db, job)
            except Exception:  # a bug in one job must not stop the queue
                logger.exception("ai job crashed", extra={"fields": {"job": job.id, "kind": job.kind}})
                db.rollback()
                still = db.get(AIJob, job.id)
                if still is not None:
                    _finish(db, still, "failed", "Something went wrong running this job.")
        ran += 1
    return ran


def requeue_stale(db: Session) -> int:
    """Jobs left "running" by a process that died: back to the queue, or failed after 3 tries."""
    cutoff = utcnow() - timedelta(seconds=settings.LLM_TIMEOUT_SECONDS + 120)
    stale = db.query(AIJob).filter(AIJob.status == "running", AIJob.started_at < cutoff).all()
    for job in stale:
        if job.attempts >= MAX_ATTEMPTS_INTERRUPTED:
            job.status, job.error, job.finished_at = "failed", "The job was interrupted too many times.", utcnow()
        else:
            job.status, job.run_after = "queued", utcnow()
    db.commit()
    return len(stale)


def prune(db: Session) -> int:
    cutoff = utcnow() - timedelta(days=RETENTION_DAYS)
    removed = (db.query(AIJob).filter(AIJob.created_at < cutoff, AIJob.status.in_(("done", "failed", "skipped")))
               .delete(synchronize_session=False))
    db.commit()
    return removed


class Worker(threading.Thread):
    """Runs AI jobs in the background of the API process."""

    POLL_SECONDS = 3
    HOUSEKEEPING_SECONDS = 300

    def __init__(self):
        super().__init__(name="crm-ai-worker", daemon=True)
        self.stop = threading.Event()

    def run(self) -> None:
        last_housekeeping = 0.0
        while not self.stop.is_set():
            _wake.wait(self.POLL_SECONDS)
            _wake.clear()
            if self.stop.is_set():
                return
            try:
                if _time.monotonic() - last_housekeeping > self.HOUSEKEEPING_SECONDS:
                    last_housekeeping = _time.monotonic()
                    with SessionLocal() as db:
                        requeue_stale(db)
                        prune(db)
                run_pending()
            except Exception:  # keep the worker alive; the error is logged
                logger.exception("ai worker step failed")

    def shutdown(self) -> None:
        self.stop.set()
        _wake.set()
