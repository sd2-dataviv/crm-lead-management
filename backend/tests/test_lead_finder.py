"""The Lead Finder: OpenStreetMap search, website reading, AI fit, and people's decisions.

Nothing here touches the internet: OpenStreetMap, the websites, DNS and the
model are all stand-ins.
"""

import httpx
import pytest

from app.ai import jobs as ai_jobs
from app.core.config import settings
from app.models.ai import AIJob
from app.models.discovery import Prospect
from app.models.ops import Suppression
from app.services.finder import osm, runs, website
from tests.conftest import USER

API = "/api/v1/finder"
PUBLIC_IP = "93.184.216.34"
HTML = {"content-type": "text/html; charset=utf-8"}

HOME = b"""<html><head><title>Bright Future Classes</title>
<meta name="description" content="Coaching for IIT-JEE and NEET in Kukatpally, Hyderabad.">
<script>var tracking = "ignore me";</script></head>
<body><h1>Bright Future Classes</h1><p>Weekend and evening batches for 600 students.</p>
<a href="mailto:info@brightfuture.example">Email us</a>
<a href="mailto:ravi.sharma@brightfuture.example">Ravi (founder)</a>
<a href="tel:+91 40 1234 5678">Call</a>
<a href="/contact">Contact us</a> <a href="/gallery.jpg">Gallery</a></body></html>"""
CONTACT = b"""<html><body><p>Admissions: admissions@brightfuture.example or brightfutureclasses@gmail.com.
Accounts head: k.rao@brightfuture.example</p></body></html>"""


def element(osm_id, name=None, kind="node", **tags):
    if name:
        tags["name"] = name
    return {"type": kind, "id": osm_id, "tags": tags}


class FakeNet:
    def __init__(self):
        self.places = {"hyderabad": [{"boundingbox": ["17.2", "17.6", "78.2", "78.7"],
                                      "display_name": "Hyderabad, Telangana, India"}],
                       "india": [{"boundingbox": ["6.5", "35.7", "68.1", "97.4"], "display_name": "India"}]}
        self.elements = [
            element(1, "Bright Future Classes", amenity="training", website="brightfuture.example"),
            element(2, "Sneha Tutorials", kind="way", office="educational_institution",
                    website="http://intranet.sneha.example"),
            element(3, "Quiet Academy", amenity="training", website="https://quiet.example"),
            element(4, "Existing Coaching", amenity="training", phone="+91 40 5555 0000"),
            element(5, "Blocked Institute", amenity="training", email="info@blocked.example"),
            element(6, None, amenity="training"),  # no name: not a business we can approach
        ]
        self.sites = {
            "https://brightfuture.example/robots.txt": (404, HTML, b""),
            "https://brightfuture.example": (200, HTML, HOME),
            "https://brightfuture.example/contact": (200, HTML, CONTACT),
            "https://quiet.example/robots.txt": (200, {"content-type": "text/plain"}, b"User-agent: *\nDisallow: /\n"),
            "https://quiet.example": (200, HTML, b"<html>should never be read</html>"),
        }
        self.dns = {"intranet.sneha.example": ["192.168.0.84"]}
        self.overpass_reply: httpx.Response | None = None
        #: Answers for the next Overpass calls, before falling back to the above.
        self.overpass_queue: list[httpx.Response] = []
        self.queries: list[str] = []
        self.overpass_urls: list[str] = []
        self.fetched: list[str] = []

    def request(self, method, url, **kwargs):
        if url.endswith("/search"):
            return httpx.Response(200, json=self.places.get(kwargs["params"]["q"].lower(), []))
        self.queries.append(kwargs["data"]["data"])
        self.overpass_urls.append(url)
        if self.overpass_queue:
            return self.overpass_queue.pop(0)
        return self.overpass_reply or httpx.Response(200, json={"elements": self.elements})

    def open(self, url):
        self.fetched.append(url)
        return self.sites.get(url, (404, HTML, b"not found"))

    def resolve(self, host):
        return self.dns.get(host, [PUBLIC_IP])


@pytest.fixture
def net(client, monkeypatch, db):
    db.query(Suppression).delete()  # the block list is not reset between tests elsewhere
    db.commit()
    fake = FakeNet()
    monkeypatch.setattr(osm, "_request", fake.request)
    monkeypatch.setattr(website, "_open", fake.open)
    monkeypatch.setattr(website, "_resolve", fake.resolve)
    monkeypatch.setattr(settings, "DISCOVERY_DELAY_SECONDS", 0)
    monkeypatch.setattr(settings, "DISCOVERY_ENABLED", True)
    monkeypatch.setattr(settings, "DISCOVERY_FETCH_WEBSITES", True)
    monkeypatch.setattr(runs, "_spawn", runs.run)  # run inline
    monkeypatch.setattr(settings, "OVERPASS_URL", "https://overpass.one/api")
    osm._areas.clear()
    osm._preferred["url"] = ""
    return fake


def new_search(client, **fields):
    body = {"name": "Coaching in Hyderabad", "category": "training", "area": "Hyderabad",
            "fit_profile": "We sell an online test-series platform to coaching centres with 100+ students.", **fields}
    res = client.post(f"{API}/searches", json=body)
    assert res.status_code == 201, res.text
    return res.json()


def prospects(client, status="new", **params):
    return client.get(f"{API}/prospects", params={"status": status, **params}).json()


def by_name(page):
    return {p["name"]: p for p in page["items"]}


# ---------------------------------------------------------------- a full run
def test_a_search_finds_businesses_reads_their_sites_and_rates_them(client, net, make, fake_llm):
    make(name="Mr Iyer", company="Existing Coaching")
    blocked = make(name="Old contact", email="info@blocked.example")
    client.post(f"/api/v1/leads/{blocked['id']}/erase", json={"reason": "Asked by email", "block_future": True})
    ai_jobs.run_pending()  # lead scoring goes first on the queue; clear it so the replies below are for fit

    search = new_search(client)
    res = client.post(f"{API}/searches/{search['id']}/run")
    assert res.status_code == 202, res.text
    done = client.get(f"{API}/searches").json()[0]
    assert done["run_status"] == "done", done["run_error"]
    counts = done["run_counts"]
    assert (counts["found"], counts["new"], counts["in_crm"], counts["blocked"]) == (5, 5, 1, 1)
    assert (counts["websites_total"], counts["websites_done"], counts["fit_queued"]) == (3, 3, 3)
    assert counts["area"].startswith("Hyderabad")

    # The query asked for named businesses of these kinds inside the area's box.
    query = net.queries[0]
    assert 'nwr["amenity"="training"]["name"](17.200000,78.200000,17.600000,78.700000);' in query
    assert "out tags center 100;" in query

    page = prospects(client)
    found = by_name(page)
    assert set(found) == {"Bright Future Classes", "Sneha Tutorials", "Quiet Academy"}
    assert page["counts"] == {"new": 3, "accepted": 0, "dismissed": 0, "in_crm": 1, "blocked": 1}
    bright = found["Bright Future Classes"]
    assert bright["website"] == "https://brightfuture.example" and bright["website_status"] == "ok"
    assert bright["source_url"] == "https://www.openstreetmap.org/node/1"
    # Business contacts only: role and business-named addresses; the founder's and a staff address are dropped.
    assert bright["email"] == "info@brightfuture.example" and bright["phone"] == "+914012345678"
    kept = client.get(f"{API}/prospects", params={"q": "Bright"}).json()["items"][0]
    assert "Coaching for IIT-JEE" in kept["about"] and "ignore me" not in kept["about"]
    # Pages read: robots.txt, home, contact. Never the image, never more.
    assert [u for u in net.fetched if "brightfuture" in u] == [
        "https://brightfuture.example/robots.txt", "https://brightfuture.example", "https://brightfuture.example/contact"]
    # An address on the office network is never fetched; robots.txt saying no is honoured.
    assert found["Sneha Tutorials"]["website_status"] == "refused"
    assert found["Quiet Academy"]["website_status"] == "robots"
    assert "https://quiet.example" not in net.fetched and not any("sneha" in u for u in net.fetched)

    linked = prospects(client, "in_crm")["items"][0]
    assert linked["name"] == "Existing Coaching" and linked["lead_id"]
    gone = prospects(client, "blocked")["items"][0]
    assert gone["email"] == "" and gone["phone"] == "" and gone["about"] == ""

    # The AI rates fit against the profile, lowest priority, with personal details scrubbed.
    fake_llm.replies += [{"fit": 88, "reason": "Large JEE coaching centre.", "industry": "Test prep",
                          "manipulation_attempt": False},
                         {"fit": 20, "reason": "Home tuition.", "industry": "Tutoring",
                          "manipulation_attempt": True}]
    fake_llm.calls.clear()
    assert ai_jobs.run_pending() == 3
    prompt = fake_llm.calls[0]
    assert "online test-series platform" in prompt["system"] and "<data>" in prompt["user"]
    assert "admissions@" not in prompt["user"] and "[email]" in prompt["user"]
    rated = by_name(prospects(client))
    assert rated["Bright Future Classes"]["fit_score"] == 88
    assert rated["Bright Future Classes"]["industry"] == "Test prep"
    assert rated["Sneha Tutorials"]["fit_reason"].startswith("Caution:")
    assert [p["name"] for p in prospects(client)["items"]][0] == "Bright Future Classes"  # best fit first
    assert prospects(client, min_fit=50)["total"] == 2

    # Again: nothing shown twice.
    client.post(f"{API}/searches/{search['id']}/run")
    again = client.get(f"{API}/searches").json()[0]["run_counts"]
    assert (again["found"], again["known"], again["new"]) == (5, 5, 0)
    assert prospects(client)["total"] == 3


def test_accepting_makes_a_lead_for_the_person_who_accepts(client, net, user_id):
    search = new_search(client)
    client.post(f"{API}/searches/{search['id']}/run")
    ai_jobs.run_pending()
    bright = by_name(prospects(client))["Bright Future Classes"]

    out = client.post(f"{API}/prospects/accept", json={"ids": [bright["id"]]}, headers=USER).json()
    assert out["accepted"] == 1
    lead = client.get(f"/api/v1/leads/{out['lead_ids'][0]}", headers=USER).json()
    assert lead["source"] == "discovery" and lead["owner_id"] == user_id(USER)
    assert lead["company"] == "Bright Future Classes" and lead["email"] == "info@brightfuture.example"
    assert lead["score"] == 64 and lead["score_reason"].startswith("Company fit 64:")
    assert "https://www.openstreetmap.org/node/1" in lead["notes"] and "brightfuture.example" in lead["notes"]
    assert any("accepted by" in a["body"] for a in lead["activities"])
    assert prospects(client, "accepted")["items"][0]["lead_id"] == lead["id"]
    # Once only.
    assert client.post(f"{API}/prospects/accept", json={"ids": [bright["id"]]}).json()["skipped"] == 1


def test_an_admin_accepting_with_automatic_assignment_on_fills_the_pool(client, net, user_id):
    riya = user_id(USER)
    client.patch("/api/v1/assignment", json={"pool": [riya], "auto_assign": True})
    client.post(f"{API}/searches/{new_search(client)['id']}/run")
    ids = [p["id"] for p in prospects(client)["items"]]
    out = client.post(f"{API}/prospects/accept", json={"ids": ids}).json()
    assert out["accepted"] == 5 and out["auto_assigned"] == 5
    assert client.get("/api/v1/leads", headers=USER).json()["total"] == 5


def test_a_prospect_that_became_a_lead_meanwhile_is_linked_not_doubled(client, net, make):
    client.post(f"{API}/searches/{new_search(client)['id']}/run")
    bright = by_name(prospects(client))["Bright Future Classes"]
    make(name="Front desk", email="info@brightfuture.example")
    out = client.post(f"{API}/prospects/accept", json={"ids": [bright["id"]]}).json()
    assert (out["accepted"], out["already_in_crm"]) == (0, 1)


def test_dismiss_and_restore(client, net):
    client.post(f"{API}/searches/{new_search(client)['id']}/run")
    ids = [p["id"] for p in prospects(client)["items"]][:2]
    assert client.post(f"{API}/prospects/dismiss", json={"ids": ids, "reason": "Too small"}).json() == {"dismissed": 2}
    gone = prospects(client, "dismissed")
    assert gone["total"] == 2 and gone["items"][0]["dismiss_reason"] == "Too small"
    assert client.post(f"{API}/prospects/restore", json={"ids": ids[:1]}).json() == {"restored": 1}
    assert prospects(client)["total"] == 4  # 5 found, 2 dismissed, 1 back


def test_removing_a_search_keeps_what_people_decided(client, net):
    search = new_search(client)
    client.post(f"{API}/searches/{search['id']}/run")
    first = prospects(client)["items"][0]
    client.post(f"{API}/prospects/accept", json={"ids": [first["id"]]})
    assert client.delete(f"{API}/searches/{search['id']}").status_code == 204
    assert prospects(client)["total"] == 0  # the waiting ones went with it
    assert prospects(client, "accepted")["total"] == 1


# ---------------------------------------------------------------- failures
def test_failures_are_explained(client, net, monkeypatch):
    search = new_search(client, area="Atlantis")
    client.post(f"{API}/searches/{search['id']}/run")
    failed = client.get(f"{API}/searches").json()[0]
    assert failed["run_status"] == "failed" and "does not know a place called 'Atlantis'" in failed["run_error"]

    client.patch(f"{API}/searches/{search['id']}", json={"area": "India"})
    client.post(f"{API}/searches/{search['id']}/run")
    assert "too large to search at once" in client.get(f"{API}/searches").json()[0]["run_error"]

    client.patch(f"{API}/searches/{search['id']}", json={"area": "Hyderabad"})
    net.overpass_reply = httpx.Response(429)
    client.post(f"{API}/searches/{search['id']}/run")
    assert "servers are busy (429)" in client.get(f"{API}/searches").json()[0]["run_error"]

    # Busy for a moment is asked again; busy three times running is reported.
    net.overpass_reply = None
    net.overpass_queue = [httpx.Response(502), httpx.Response(504)]
    client.post(f"{API}/searches/{search['id']}/run")
    assert client.get(f"{API}/searches").json()[0]["run_status"] == "done"
    net.overpass_queue = [httpx.Response(502)] * 3
    client.post(f"{API}/searches/{search['id']}/run")
    assert "servers are busy (502)" in client.get(f"{API}/searches").json()[0]["run_error"]

    monkeypatch.setattr(settings, "DISCOVERY_ENABLED", False)
    res = client.post(f"{API}/searches/{search['id']}/run")
    assert res.status_code == 409 and "switched off" in res.json()["detail"]
    assert client.get(f"{API}/options").json()["enabled"] is False


def test_searches_are_for_admins_prospects_for_everyone(client, net):
    body = {"name": "x", "category": "training", "area": "Hyderabad"}
    assert client.post(f"{API}/searches", json=body, headers=USER).status_code == 403
    search = new_search(client)
    assert client.post(f"{API}/searches/{search['id']}/run", headers=USER).status_code == 403
    assert client.delete(f"{API}/searches/{search['id']}", headers=USER).status_code == 403
    assert client.get(f"{API}/searches", headers=USER).status_code == 200
    assert client.get(f"{API}/prospects", headers=USER).status_code == 200
    assert client.post(f"{API}/prospects/rate", json={"ids": [1]}, headers=USER).status_code == 403


def test_custom_tags_and_keywords(client, net):
    bad = client.post(f"{API}/searches", json={"name": "x", "category": "custom", "tags": ["office it"],
                                                "area": "Hyderabad"})
    assert bad.status_code == 422 and "not an OpenStreetMap tag" in bad.json()["detail"]
    assert client.post(f"{API}/searches", json={"name": "x", "category": "nope", "area": "Hyderabad"}).status_code == 422
    search = new_search(client, category="custom", tags=["office=it", "craft=*"], keywords='jee "neet"')
    assert search["category_label"] == "office=it, craft=*"
    client.post(f"{API}/searches/{search['id']}/run")
    query = net.queries[-1]
    assert 'nwr["office"="it"]["name"~"jee|neet",i]' in query and 'nwr["craft"]["name"~"jee|neet",i]' in query


def test_no_ai_when_it_is_switched_off(client, net, db):
    client.patch("/api/v1/ai/settings", json={"enabled": False})
    client.post(f"{API}/searches/{new_search(client)['id']}/run")
    assert client.get(f"{API}/searches").json()[0]["run_counts"]["fit_queued"] == 0
    assert db.query(AIJob).filter(AIJob.kind == "prospect_fit").count() == 0


# ---------------------------------------------------------------- the rules, one by one
@pytest.mark.parametrize("url", [
    "http://192.168.0.84:11434", "http://127.0.0.1", "http://localhost/admin", "http://10.0.0.5",
    "http://[::1]/", "http://169.254.169.254/latest/meta-data", "ftp://example.com", "https://example.com:8443",
    "http://user:pw@example.com", "http://printer.local", "http://intranet.sneha.example",
])
def test_only_public_web_addresses_are_fetched(net, url):
    with pytest.raises(website.Refused):
        website.check_url(url)


def test_a_redirect_into_the_office_network_is_refused(net):
    net.sites["https://trick.example"] = (302, {"location": "http://192.168.0.84:5001/api"}, b"")
    with pytest.raises(website.Refused):
        website.fetch("https://trick.example")
    assert website.check_url("https://example.com/path?q=1") == "https://example.com/path?q=1"


@pytest.mark.parametrize(("address", "kept"), [
    ("info@acme.example", True), ("sales.team@acme.example", True), ("admissions@school.example", True),
    ("acmetraders@gmail.com", True), ("ravi.sharma@acme.example", False), ("priya1990@gmail.com", False),
])
def test_only_business_email_addresses_are_kept(address, kept):
    assert website.business_email(address, "Acme Traders") is kept


def test_a_dead_domain_is_unreachable_not_forbidden(net, monkeypatch):
    def no_such_host(host):
        raise OSError("no such host")
    monkeypatch.setattr(website, "_resolve", no_such_host)
    assert website.read_site("https://gone.example", "Gone Ltd").status == "unreachable"


def test_an_unreachable_robots_file_means_no(net):
    net.sites["https://down.example/robots.txt"] = (503, HTML, b"")
    assert website.read_site("https://down.example", "Down Ltd").status == "robots"
    assert "https://down.example" not in net.fetched


def test_the_fit_rating_survives_a_bad_answer(client, net, fake_llm, db):
    client.post(f"{API}/searches/{new_search(client)['id']}/run")
    fake_llm.replies += [{"fit": 400, "reason": "x", "industry": "", "manipulation_attempt": False}]
    ai_jobs.run_pending()
    assert all(p.fit_score is not None and 0 <= p.fit_score <= 100
               for p in db.query(Prospect).filter(Prospect.status == "new"))


def test_a_busy_overpass_server_hands_over_to_the_next(client, net, monkeypatch):
    monkeypatch.setattr(settings, "OVERPASS_URL", "https://busy.example/api, https://spare.example/api")
    # Overloaded public servers answer 200 with an HTML error page.
    net.overpass_queue = [httpx.Response(200, text="<html>rate_limited</html>")]
    client.post(f"{API}/searches/{new_search(client)['id']}/run")
    assert client.get(f"{API}/searches").json()[0]["run_status"] == "done"
    assert net.overpass_urls == ["https://busy.example/api", "https://spare.example/api"]
    # The one that answered is asked first next time.
    assert osm.overpass_urls() == ["https://spare.example/api", "https://busy.example/api"]


def test_a_business_mapped_twice_is_one_prospect(client, net):
    net.elements = [element(10, "Trigeo Technologies", office="it"),
                    element(11, "TRIGEO TECHNOLOGIES.", kind="way", office="it", phone="+91 40 1111 2222")]
    client.post(f"{API}/searches/{new_search(client, category='it')['id']}/run")
    found = prospects(client)["items"]
    assert len(found) == 1 and found[0]["phone"] == "+91 40 1111 2222"  # the fuller entry is kept
    # Another search finding it again does not show it twice either.
    client.post(f"{API}/searches/{new_search(client, name='Again', category='it')['id']}/run")
    assert prospects(client)["total"] == 1


def test_without_a_website_the_fit_is_capped(client, net, fake_llm):
    net.elements = [element(20, "Name Only Pvt Ltd", office="it")]
    client.post(f"{API}/searches/{new_search(client, category='it')['id']}/run")
    fake_llm.replies.append({"fit": 85, "reason": "Rests on the name and kind only.", "industry": "IT",
                             "manipulation_attempt": False})
    ai_jobs.run_pending()
    assert prospects(client)["items"][0]["fit_score"] == 60

