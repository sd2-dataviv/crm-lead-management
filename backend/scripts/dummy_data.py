"""
Load realistic dummy data into a running CRM and check the app agrees with it.

Everything goes through the public HTTP API (by default via the UI's nginx at
localhost:5173), exactly the way real leads arrive:

  1. intake    — social comments/DMs, incl. low scores, repeat senders, a re-send
  2. CSV       — a spreadsheet import with a bad email, a bad score and duplicates
  3. manual    — leads added by hand, incl. a duplicate that must be refused
  4. funnel    — owners, values, follow-up dates, calls/notes, and stage moves
  5. verify    — dashboard numbers, filters, board and export against what was loaded

Dummy leads are recognisable — intake refs start with "dummy:", typed-in emails
end in "@dummy.example" — so they can be removed again:

    python scripts/dummy_data.py            # load + verify
    python scripts/dummy_data.py --reset    # remove old dummy leads first, then load
    python scripts/dummy_data.py --remove   # only remove dummy leads

Standard library only. The intake token is read from INTAKE_TOKEN or ../.env.

Sign-in: against a stack in dev mode (the local default) nothing is needed.
Against platform sign-in, pass an ADMIN's WorkflowHub token with --token (or
CRM_TOKEN) — loading, assigning, exporting and removing are admin actions.
Leads are assigned to the signed-in person or left unassigned: v2 owners are
real users, and other people appear only once they have signed in.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import os
import random
import sys
import urllib.error
import urllib.request
import uuid
from datetime import date, timedelta
from pathlib import Path

THRESHOLD = 55
MARK_REF = "dummy:"
MARK_EMAIL = "@dummy.example"

FIRST = ["Aarav", "Ananya", "Vivaan", "Diya", "Aditya", "Isha", "Arjun", "Kavya", "Rohan", "Meera",
         "Kabir", "Saanvi", "Vihaan", "Nisha", "Karan", "Pooja", "Siddharth", "Riya", "Yash", "Tara",
         "Nikhil", "Sneha", "Rahul", "Aditi", "Varun", "Neha", "Manish", "Shreya", "Amit", "Divya",
         "Harsh", "Lakshmi", "Farhan", "Zoya", "Gaurav", "Ira", "Dev", "Simran", "Kunal", "Anjali"]
LAST = ["Sharma", "Iyer", "Reddy", "Nair", "Gupta", "Patel", "Menon", "Joshi", "Kulkarni", "Das",
        "Singh", "Rao", "Banerjee", "Chopra", "Pillai", "Mehta", "Bose", "Khan", "Verma", "Shetty"]
CITIES = ["Bengaluru", "Mumbai", "Pune", "Hyderabad", "Chennai", "Delhi", "Kochi", "Jaipur", "Ahmedabad", "Kolkata"]
COMPANIES = ["Finlytics", "Shah Exports", "Nimbus Retail", "Kaveri Foods", "BluePeak Labs", "Orbit Logistics",
             "Saffron Health", "UrbanNest Realty", "Tidewave Media", "Granite Infra", "Lotus Edtech", "Monsoon Apparel"]
INTERESTS = ["Data science course pricing", "Corporate training batch", "Weekend batch availability",
             "Placement programme", "AI workshop for managers", "EMI / instalment options", "Scholarships",
             "Power BI certification", "Python for beginners", "Free demo class", "Bulk licences for team"]
HOT = ["What's the fee for the {i}? Is EMI available?", "Can someone call me about the {i}? I can start next month.",
       "We need a quote for {i} for 12 people.", "Please DM me details on the {i} — ready to enrol.",
       "Is there a seat left for the {i}? Want to pay this week."]
WARM = ["Is the {i} still running in January?", "How long is the {i}?", "Do you have reviews from the {i}?",
        "Interested in the {i}, sending the link to my manager."]
COLD = ["Nice post!", "Loved this reel 🔥", "Following for more", "Great content as always", "First!"]
LOST_REASONS = ["Chose a competitor", "Budget cut this quarter", "Went quiet after the proposal", "Timing — will revisit next year"]
DQ_REASONS = ["Student looking for a free seat only", "Spam / follower-selling", "Outside our service area", "Wants a job, not a course"]


# ---------------------------------------------------------------------- http
class Api:
    def __init__(self, base: str, token: str, session: str = ""):
        self.base, self.token, self.session = base.rstrip("/"), token, session
        # /api/auth/... lives beside /api/v1, not under it.
        self.origin = self.base.rsplit("/api/", 1)[0]

    def call(self, method: str, path: str, body=None, *, expect=(200, 201, 204), raw=False, headers=None):
        data, hdrs = None, dict(headers or {})
        if isinstance(body, bytes):
            data = body
        elif body is not None:
            data = json.dumps(body).encode()
            hdrs["Content-Type"] = "application/json"
        if path.startswith("/intake"):
            hdrs["X-Intake-Token"] = self.token
        if self.session:
            hdrs["Authorization"] = f"Bearer {self.session}"
        url = (self.origin if path.startswith("/api/") else self.base) + path
        req = urllib.request.Request(url, data=data, method=method, headers=hdrs)
        try:
            with urllib.request.urlopen(req, timeout=30) as res:
                status, payload = res.status, res.read()
        except urllib.error.HTTPError as err:
            status, payload = err.code, err.read()
        except urllib.error.URLError as err:
            sys.exit(f"Cannot reach {self.base}: {err.reason}. Is the stack running (docker compose ps)?")
        if status not in expect:
            raise AssertionError(f"{method} {path} -> {status} (expected {expect}): {payload[:300]!r}")
        if raw:
            return status, payload
        return status, (json.loads(payload) if payload else None)

    def get(self, path):
        return self.call("GET", path)[1]

    def all_leads(self, query=""):
        out, offset = [], 0
        while True:
            page = self.get(f"/leads?limit=200&offset={offset}{'&' + query if query else ''}")
            out += page["items"]
            offset += page["limit"]
            if offset >= page["total"]:
                return out

    def upload_csv(self, text: str):
        boundary = uuid.uuid4().hex
        body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"dummy.csv\"\r\n"
                f"Content-Type: text/csv\r\n\r\n").encode() + text.encode("utf-8") + f"\r\n--{boundary}--\r\n".encode()
        return self.call("POST", "/leads/import", body,
                         headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})[1]


def is_dummy(lead: dict) -> bool:
    return (lead.get("external_ref") or "").startswith(MARK_REF) or lead["email"].endswith(MARK_EMAIL)


def remove_dummy(api: Api) -> int:
    doomed = [l for l in api.all_leads() if is_dummy(l)]
    for lead in doomed:
        api.call("DELETE", f"/leads/{lead['id']}")
    return len(doomed)


def read_token() -> str:
    if os.environ.get("INTAKE_TOKEN"):
        return os.environ["INTAKE_TOKEN"]
    env = Path(__file__).resolve().parents[2] / ".env"
    if env.is_file():
        for line in env.read_text(encoding="utf-8").splitlines():
            if line.startswith("INTAKE_TOKEN="):
                return line.split("=", 1)[1].strip()
    return ""


# ------------------------------------------------------------------- checks
class Checks:
    def __init__(self):
        self.failed = 0

    def eq(self, label, actual, expected):
        ok = actual == expected
        self.failed += not ok
        print(f"  [{'PASS' if ok else 'FAIL'}] {label}: {actual}" + ("" if ok else f"  (expected {expected})"))


# --------------------------------------------------------------------- main
def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--base", default="http://localhost:5173/api/v1")
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--reset", action="store_true", help="remove existing dummy leads first")
    parser.add_argument("--remove", action="store_true", help="only remove dummy leads, then exit")
    parser.add_argument("--token", default=os.environ.get("CRM_TOKEN", ""),
                        help="an admin's WorkflowHub token, when the stack uses platform sign-in")
    args = parser.parse_args()

    api = Api(args.base, read_token(), args.token)
    me = api.get("/api/auth/me")["user"]
    if me["role"] != "admin":
        sys.exit(f"Signed in as {me['full_name']} ({me['role']}). Loading dummy data needs an admin.")
    rng = random.Random(args.seed)
    check = Checks()

    if args.remove or args.reset:
        print(f"Removed {remove_dummy(api)} dummy lead(s).")
        if args.remove:
            return
    if any(is_dummy(l) for l in api.all_leads()):
        sys.exit("Dummy leads are already loaded. Use --reset to reload them or --remove to clear them.")

    today = date.today()
    base = api.get(f"/leads/summary?today={today}")
    names = rng.sample([f"{f} {l}" for f in FIRST for l in LAST], 80)

    # ------------------------------------------------------------- 1. intake
    print("1. Intake (social comments and DMs)")
    items, made = [], set()
    expected = {"created": 0, "merged": 0, "below_threshold": 0}
    for n, name in enumerate(names[:36]):
        handle = name.lower().replace(" ", ".") + str(rng.randint(1, 99))
        platform = rng.choice(["instagram", "instagram", "facebook", "linkedin"])
        interest = rng.choice(INTERESTS)
        for m in range(rng.choice([1, 1, 1, 2])):  # a quarter of people write twice
            tier = rng.choices(["hot", "warm", "cold"], [45, 35, 20])[0]
            score = {"hot": rng.randint(70, 96), "warm": rng.randint(45, 69), "cold": rng.randint(5, 30)}[tier]
            text = rng.choice({"hot": HOT, "warm": WARM, "cold": COLD}[tier]).format(i=interest.lower())
            category = "lead" if tier == "hot" and rng.random() < 0.6 else ""
            items.append(dict(
                external_ref=f"{MARK_REF}intake:{n}:{m}", name=name, handle=handle, platform=platform,
                kind=rng.choice(["comment", "message"]), message=text, interest=interest if tier != "cold" else "",
                score=score, category=category, location=rng.choice(CITIES),
                score_reason={"hot": "Asks about price, a call, or enrolling.", "warm": "Asks about schedule or details.",
                              "cold": "Praise only — no buying signal."}[tier],
            ))
            if score < THRESHOLD and category != "lead":
                expected["below_threshold"] += 1
            elif handle in made:
                expected["merged"] += 1
            else:
                made.add(handle)
                expected["created"] += 1

    result = api.call("POST", "/intake/leads", {"items": items})[1]
    check.eq("intake created", result["created"], expected["created"])
    check.eq("intake merged into an existing lead", result["merged"], expected["merged"])
    check.eq("intake ignored as below threshold", result["below_threshold"], expected["below_threshold"])
    again = api.call("POST", "/intake/leads", {"items": items})[1]
    passed = expected["created"] + expected["merged"]
    check.eq("re-sending the batch creates nothing", (again["created"], again["already_imported"]), (0, passed))
    req = urllib.request.Request(args.base + "/intake/leads", data=json.dumps({"items": items[:1]}).encode(),
                                 method="POST", headers={"Content-Type": "application/json", "X-Intake-Token": "wrong"})
    try:
        urllib.request.urlopen(req, timeout=10)
        bad_token = 200
    except urllib.error.HTTPError as err:
        bad_token = err.code
    check.eq("intake with a wrong token is refused", bad_token, 401)

    # ------------------------------------------------------------ 2. manual
    print("2. Manual entry")
    manual = []
    for name in names[36:46]:
        company = rng.choice(COMPANIES)
        body = dict(name=name, email=name.lower().replace(" ", ".") + MARK_EMAIL, company=company,
                    phone=f"+91 9{rng.randint(100000000, 999999999)}", location=rng.choice(CITIES),
                    source=rng.choice(["referral", "event", "manual", "email"]), interest=rng.choice(INTERESTS),
                    message=f"Met at the {rng.choice(['Pune', 'Bengaluru', 'Mumbai'])} meetup; wants a proposal.",
                    score=rng.randint(40, 90))
        manual.append(api.call("POST", "/leads", body)[1])
    check.eq("manual leads created", len(manual), 10)
    status, dup = api.call("POST", "/leads", {"name": "Someone Else", "email": manual[0]["email"].upper()}, expect=(409,))
    check.eq("duplicate email refused, pointing at the original", dup["detail"]["duplicate_id"], manual[0]["id"])

    # --------------------------------------------------------------- 3. CSV
    print("3. CSV import")
    rows = ["Full Name,E-mail,Mobile,Company Name,City,Lead Score,Deal Value,Interested In,Favourite Colour"]
    for name in names[46:66]:
        rows.append(f"{name},{name.lower().replace(' ', '_')}{MARK_EMAIL},+91 98{rng.randint(10000000, 99999999)},"
                    f"{rng.choice(COMPANIES)},{rng.choice(CITIES)},{rng.randint(30, 95)},\"{rng.randint(2, 40)},000\","
                    f"{rng.choice(INTERESTS)},blue")
    rows.append(f"Bad Email,not-an-email,,,,50,,,")                                   # error
    rows.append(f"Bad Score,bad.score{MARK_EMAIL},,,,250,,,")                          # error
    rows.append(f"Copy Of Manual,{manual[1]['email']},,,,50,,,")                      # duplicate of a manual lead
    rows.append(rows[1].replace(names[46], "Same Person Again", 1))                    # duplicate within the file
    imported = api.upload_csv("\n".join(rows) + "\n")
    check.eq("CSV rows imported", imported["created"], 20)
    check.eq("CSV duplicates skipped", imported["skipped_duplicates"], 2)
    check.eq("CSV rows rejected (with row numbers)", [e["row"] for e in imported["errors"]], [22, 23])
    check.eq("CSV columns ignored", imported["ignored_columns"], ["Favourite Colour"])

    # ------------------------------------------------------------ 4. funnel
    print("4. Working the funnel")
    leads = [l for l in api.all_leads() if is_dummy(l)]
    total = expected["created"] + 10 + 20
    check.eq("dummy leads in the CRM", len(leads), total)

    targets = rng.choices(["new", "qualified", "contacted", "converted", "disqualified", "lost"],
                          [25, 20, 20, 12, 13, 10], k=len(leads))
    targets[:2] = ["disqualified", "converted"]  # make sure both are exercised early
    final = {s: 0 for s in ["new", "qualified", "contacted", "converted", "disqualified", "lost"]}
    open_value = won_value = overdue = due_today = 0.0
    converted_id = None
    refused_without_reason = None

    for lead, target in zip(leads, targets):
        lid = lead["id"]
        value = rng.choice([None, 15000, 25000, 40000, 60000, 90000, 150000, 400000])
        offset = rng.choice([-6, -2, -1, 0, 0, 1, 3, 6, 12, None])
        due = (today + timedelta(days=offset)).isoformat() if offset is not None else None
        patch = {"owner_id": rng.choice([me["id"], me["id"], None]), "value_estimate": value, "next_action_due": due,
                 "next_action": rng.choice(["Send fee structure", "Share proposal", "Book demo class",
                                            "Call back after 6pm", "Email brochure"]) if due else ""}
        api.call("PATCH", f"/leads/{lid}", patch)

        path = {"new": [], "qualified": ["qualified"], "contacted": ["qualified", "contacted"],
                "converted": ["qualified", "contacted", "converted"], "disqualified": ["disqualified"],
                "lost": ["qualified", "contacted", "lost"]}[target]
        for step in path:
            reason = ""
            if step == "disqualified":
                if refused_without_reason is None:
                    refused_without_reason = api.call("POST", f"/leads/{lid}/status", {"status": step}, expect=(400,))[0]
                reason = rng.choice(DQ_REASONS)
            elif step == "lost":
                reason = rng.choice(LOST_REASONS)
            api.call("POST", f"/leads/{lid}/status", {"status": step, "reason": reason})
            if step == "contacted":
                for _ in range(rng.randint(1, 2)):
                    kind = rng.choice(["call", "email", "meeting"])
                    api.call("POST", f"/leads/{lid}/activities", {"kind": kind, "body": rng.choice([
                        "Walked through the syllabus; asked for batch dates.", "Sent the fee structure and EMI plan.",
                        "Demo class done — positive, checking with family.", "Left a voicemail, will try tomorrow."])})
        if rng.random() < 0.3:
            api.call("POST", f"/leads/{lid}/activities", {"kind": "note", "body": "Prefers WhatsApp over calls."})

        final[target] += 1
        if target in ("new", "qualified", "contacted"):
            open_value += value or 0
            if due and offset < 0:
                overdue += 1
            if due and offset == 0:
                due_today += 1
        if target == "converted":
            won_value += value or 0
            converted_id = converted_id or lid
    check.eq("disqualifying without a reason is refused", refused_without_reason, 400)

    # ------------------------------------------------------------ 5. verify
    print("5. Does the app agree?")
    s = api.get(f"/leads/summary?today={today}")
    check.eq("total leads (change)", s["total"] - base["total"], total)
    for key, n in final.items():
        check.eq(f"  stage '{key}' (change)", s["by_status"].get(key, 0) - base["by_status"].get(key, 0), n)
    check.eq("open pipeline value (change)", round(s["open_pipeline_value"] - base["open_pipeline_value"]), round(open_value))
    check.eq("won value (change)", round(s["won_value"] - base["won_value"]), round(won_value))
    check.eq("overdue follow-ups (change)", s["followups_overdue"] - base["followups_overdue"], int(overdue))
    check.eq("follow-ups due today (change)", s["followups_today"] - base["followups_today"], int(due_today))

    board = api.get("/leads/board?per_column=5")
    check.eq("pipeline board totals match the dashboard",
             {k: v["total"] for k, v in board.items() if v["total"]}, {k: v for k, v in s["by_status"].items() if v})
    check.eq("Leads list 'Overdue' filter matches the dashboard",
             api.get(f"/leads?due=overdue&today={today}&limit=1")["total"], s["followups_overdue"])
    check.eq("Leads list stage tabs match the dashboard",
             {k: api.get(f"/leads?status={k}&limit=1")["total"] for k in final}, {k: s["by_status"].get(k, 0) for k in final})

    _, raw = api.call("GET", "/leads/export", raw=True)
    exported = list(csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))))
    check.eq("CSV export has every lead", len(exported), s["total"])

    detail = api.get(f"/leads/{converted_id}")
    moves = [a["meta"]["to"] for a in reversed(detail["activities"]) if a["kind"] == "status"]
    check.eq("a converted lead's timeline shows each step", moves, ["qualified", "contacted", "converted"])
    check.eq("...and records who made the call", bool(detail["qualified_by"]) and bool(detail["converted_at"]), True)

    print()
    print(f"Loaded {total} dummy leads: " + ", ".join(f"{n} {k}" for k, n in final.items()))
    print(f"Open pipeline Rs {open_value:,.0f} · won Rs {won_value:,.0f} · {int(overdue)} overdue · {int(due_today)} due today")
    if check.failed:
        sys.exit(f"{check.failed} check(s) FAILED.")
    print("All checks passed.")


if __name__ == "__main__":
    main()
