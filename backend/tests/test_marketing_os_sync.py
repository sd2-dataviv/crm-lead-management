"""Leads synced from the ai-marketing-os app over WorkflowHub's app-to-app API."""

import httpx
import pytest

from app.core.config import settings
from app.models.ops import AuditEvent
from app.services import marketing_os_sync
from tests.conftest import ADMIN, USER

SYNC = "/api/v1/marketing-os/sync"


def record(id_, **fields):
    base = {"id": id_, "name": f"Person {id_}", "handle": f"person{id_}", "email": "", "phone": "", "location": "",
            "platform": "instagram", "source": "message", "message": "How much is the course?", "interest": "Course",
            "status": "new", "score": 70, "score_reason": "Asked the price.", "owner": "", "notes": "",
            "next_action": "", "value_estimate": None, "qualified_by": "", "qualified_at": None,
            "disqualified_reason": "", "last_contacted_at": None, "engagement_item_id": None,
            "created_at": "2026-11-20T10:00:00", "profile_url": f"https://instagram.com/person{id_}",
            "conversation_url": "", "comment_url": "", "has_contact": False}
    return {**base, **fields}


class FakeMarketingOS:
    """Stands in for ai-marketing-os: answers GET /api/v1/leads from `leads`, at most 500 per call."""

    def __init__(self):
        self.leads: list[dict] = []
        self.calls: list[dict] = []
        self.reply: httpx.Response | Exception | None = None

    def __call__(self, url, headers, params):
        self.calls.append({"url": url, "headers": headers, "params": params})
        if isinstance(self.reply, Exception):
            raise self.reply
        if self.reply is not None:
            return self.reply
        rows = [l for l in self.leads if not params.get("status") or l["status"] == params["status"]]
        rows.sort(key=lambda l: -l["score"])
        return httpx.Response(200, json=rows[:500])


@pytest.fixture
def mos(client, monkeypatch, db):
    db.query(AuditEvent).filter(AuditEvent.action == marketing_os_sync.AUDIT_ACTION).delete()
    db.commit()
    fake = FakeMarketingOS()
    monkeypatch.setattr(settings, "MARKETING_OS_API_URL", "http://wfh.internal/api/app-api/marketing-os/call")
    monkeypatch.setattr(settings, "WFH_APP_KEY", "app-key-123")
    monkeypatch.setattr(settings, "MARKETING_OS_API_KEY", "")
    monkeypatch.setattr(marketing_os_sync, "_get", fake)
    return fake


def leads(client, qs=""):
    return client.get(f"/api/v1/leads?limit=200{qs}").json()["items"]


def test_a_sync_brings_new_leads_across_as_the_signed_in_admin(client, mos, db):
    mos.leads = [
        record(1, status="qualified", qualified_by="Aman", qualified_at="2026-11-21T09:00:00", score=88,
               next_action="Send fees", value_estimate=45000),
        record(2, conversation_url="https://instagram.com/direct/t/2"),
    ]
    res = client.post(SYNC)
    assert res.status_code == 200, res.text
    out = res.json()
    assert (out["found"], out["created"], out["already_imported"], out["capped"]) == (2, 2, 0, False)

    call = mos.calls[0]
    assert call["url"] == "http://wfh.internal/api/app-api/marketing-os/call/api/v1/leads"
    # As the person asking: their platform token, plus this app's key.
    assert call["headers"]["X-Auth-Token"] == "admin-token" and call["headers"]["X-Wfh-App-Key"] == "app-key-123"

    by_name = {l["name"]: l for l in leads(client)}
    first = by_name["Person 1"]
    assert first["status"] == "qualified" and first["qualified_by"] == "Aman" and first["score"] == 88
    assert first["external_ref"] == "marketing-os:lead:1" and first["created_at"].startswith("2026-11-20T10:00")
    detail = client.get(f"/api/v1/leads/{first['id']}").json()
    assert [t["title"] for t in detail["tasks"]] == ["Send fees"]
    second = client.get(f"/api/v1/leads/{by_name['Person 2']['id']}").json()
    created = next(a for a in second["activities"] if a["kind"] == "created")
    assert "Imported from ai-marketing-os." in created["body"] and "direct/t/2" in created["body"]

    # Again: nothing new, nothing doubled.
    again = client.post(SYNC).json()
    assert (again["created"], again["already_imported"]) == (0, 2)
    assert len(leads(client)) == 2
    last = client.get("/api/v1/marketing-os").json()
    assert last["connected"] is True and last["last"]["detail"]["already_imported"] == 2


def test_someone_already_in_the_crm_is_linked_not_doubled(client, mos, make):
    existing = make(name="Asha Verma", email="asha@example.com", phone="")
    mos.leads = [record(5, name="Asha V", email="ASHA@example.com", phone="+91 98480 12345", status="lost")]
    out = client.post(SYNC).json()
    assert (out["created"], out["linked"]) == (0, 1)
    lead = client.get(f"/api/v1/leads/{existing['id']}").json()
    assert lead["status"] == "new"  # what people decided in the CRM stands
    assert lead["phone"] == "+91 98480 12345"  # a blank is filled
    assert any("Also in ai-marketing-os as lead #5" in a["body"] for a in lead["activities"])
    # The link is remembered: the next sync does not link it again.
    assert client.post(SYNC).json()["already_imported"] == 1


def test_erased_people_are_not_brought_back(client, mos, make):
    lead = make(name="Gone", email="gone@example.com")
    client.post(f"/api/v1/leads/{lead['id']}/erase", json={"reason": "Asked by email", "block_future": True})
    mos.leads = [record(9, name="Gone", email="gone@example.com")]
    out = client.post(SYNC).json()
    assert (out["created"], out["suppressed"]) == (0, 1)
    assert leads(client) == []


def test_a_full_page_is_fetched_again_stage_by_stage(client, mos):
    mos.leads = [record(i, handle=f"h{i}") for i in range(1, 501)] + [record(1000 + i, handle=f"q{i}", status="qualified")
                                                                       for i in range(30)]
    out = client.post(SYNC).json()
    assert out["found"] == 530 and out["created"] == 530 and out["capped"] is True  # "new" alone holds 500
    assert {c["params"].get("status") for c in mos.calls} == {None, "new", "qualified", "contacted", "converted",
                                                              "disqualified", "lost"}


def test_new_leads_are_assigned_and_scored_like_other_arrivals(client, mos, user_id):
    riya = user_id(USER)
    client.patch("/api/v1/assignment", json={"pool": [riya], "auto_assign": True})
    mos.leads = [record(1), record(2, status="converted"), record(3, score=0, score_reason="")]
    out = client.post(SYNC).json()
    assert out["auto_assigned"] == 2  # the open ones; a closed lead is left alone
    # Scored in ai-marketing-os: that score stands. Only the unscored one is queued.
    assert out["ai_scoring_queued"] == 1
    assert len(client.get("/api/v1/leads", headers=USER).json()["items"]) == 2


def test_failures_are_explained_and_audited(client, mos, db):
    mos.reply = httpx.Response(403, json={"detail": "no"})
    res = client.post(SYNC)
    assert res.status_code == 502 and "refused the request (403)" in res.json()["detail"]
    mos.reply = httpx.ConnectTimeout("slow")
    assert "did not answer in time" in client.post(SYNC).json()["detail"]
    mos.reply = httpx.Response(200, json={"oops": True})
    assert "unexpected answer" in client.post(SYNC).json()["detail"]
    failures = db.query(AuditEvent).filter(AuditEvent.action == marketing_os_sync.AUDIT_ACTION).count()
    assert failures == 3


def test_automatic_sync_runs_only_when_due(client, mos, monkeypatch):
    mos.leads = [record(1)]
    assert client.post(f"{SYNC}?auto=true").json()["created"] == 1
    assert client.post(f"{SYNC}?auto=true").json() == {"skipped": "recent"}
    assert len(mos.calls) == 1
    # An automatic sync that fails says so quietly, and is not retried at once.
    monkeypatch.setattr(settings, "MARKETING_OS_SYNC_MINUTES", 0)
    assert client.post(f"{SYNC}?auto=true").json() == {"skipped": "recent"}  # 0 = only by hand
    monkeypatch.setattr(settings, "MARKETING_OS_SYNC_MINUTES", 15)
    monkeypatch.setattr(settings, "MARKETING_OS_API_URL", "")
    assert client.post(f"{SYNC}?auto=true").json() == {"skipped": "not_connected"}
    res = client.post(SYNC)
    assert res.status_code == 502 and "Not connected" in res.json()["detail"]


def test_only_admins_sync(client, mos):
    assert client.post(SYNC, headers=USER).status_code == 403
    assert client.get("/api/v1/marketing-os", headers=USER).status_code == 403
    assert client.post(SYNC, headers=ADMIN).status_code == 200
