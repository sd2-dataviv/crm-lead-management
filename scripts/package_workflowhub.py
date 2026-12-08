"""Build the WorkflowHub upload: dist/crm-lead-management-workflowhub.zip

    python scripts/package_workflowhub.py            # build the zip
    python scripts/package_workflowhub.py --check    # validate the manifests only (CI)

The zip holds node.yaml and docker-compose.yml at its root, the backend,
frontend, backup and searxng sources, and a .env made from deploy/workflowhub.env. It leaves out
everything the platform would choke on or must not see: node_modules, .git,
dist, virtualenvs, local databases, tests, the local compose override and the
local .env.

It refuses to build when the result would break WorkflowHub's rules or deploy
insecurely (no admin, default passwords, sign-in switched off). Standard
library only.
"""

from __future__ import annotations

import re
import secrets
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENV_FILE = ROOT / "deploy" / "workflowhub.env"
ENV_TEMPLATE = ROOT / "deploy" / "workflowhub.env.example"
OUT = ROOT / "dist" / "crm-lead-management-workflowhub.zip"

INCLUDE = ["node.yaml", "docker-compose.yml", "backend", "frontend", "backup", "searxng"]
SKIP_DIRS = {
    ".venv", "venv", "node_modules", "dist", "__pycache__", ".pytest_cache", ".git",
    "tests", "scripts", ".vite", "coverage", "test-results", "playwright-report", "e2e",
}
SKIP_FILES = re.compile(r"(\.db|\.db-shm|\.db-wal|\.sqlite3|\.pyc|\.tsbuildinfo|\.log)$|^\.env(\..*)?$")
MAX_FILES, MAX_BYTES = 10_000, 500 * 1024 * 1024


def fail(message: str) -> None:
    print(f"\n  NOT BUILT: {message}\n")
    sys.exit(1)


def read_env(path: Path) -> dict[str, str]:
    values = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, _, value = line.partition("=")
            values[key.strip()] = value.strip()
    return values


def ensure_env() -> dict[str, str]:
    if not ENV_FILE.exists():
        text = ENV_TEMPLATE.read_text(encoding="utf-8")
        text = text.replace("POSTGRES_PASSWORD=\n", f"POSTGRES_PASSWORD={secrets.token_urlsafe(24)}\n")
        ENV_FILE.write_text(text, encoding="utf-8")
        print(f"Created {ENV_FILE.relative_to(ROOT)} with a generated database password.")
    env = read_env(ENV_FILE)
    where = ENV_FILE.relative_to(ROOT)
    if env.get("AUTH_MODE") != "platform":
        fail(f"{where}: AUTH_MODE must be 'platform' — dev mode has no sign-in.")
    if not env.get("CRM_ADMIN_EMAILS"):
        fail(f"{where}: set CRM_ADMIN_EMAILS to the admin email(s), then run this again.")
    if env.get("POSTGRES_PASSWORD", "") in ("", "change-me"):
        fail(f"{where}: POSTGRES_PASSWORD is empty or the example value.")
    if env.get("INTAKE_TOKEN") and len(env["INTAKE_TOKEN"]) < 16:
        fail(f"{where}: INTAKE_TOKEN is too short (16+ characters); or leave it blank and use intake keys.")
    if env.get("LLM_BASE_URL", "").startswith("fake://") and env.get("AI_ENABLED", "true").lower() != "false":
        fail(f"{where}: LLM_BASE_URL=fake:// gives canned AI answers — set the real server, or AI_ENABLED=false.")
    for injected in ("WFH_AUTH_SERVICE_URL", "MARKETING_OS_API_URL", "WFH_APP_KEY"):
        if env.get(injected):
            fail(f"{where}: remove {injected} — WorkflowHub injects it, and this would override it.")
    if env.get("MARKETING_OS_API_KEY"):
        fail(f"{where}: remove MARKETING_OS_API_KEY — it is for local development; on WorkflowHub the sync "
             "runs as the signed-in admin.")
    return env


def check_manifests() -> None:
    node = (ROOT / "node.yaml").read_text(encoding="utf-8")
    if not re.search(r"^key:\s*crm-lead-management\b", node, re.M):
        fail("node.yaml: key must stay 'crm-lead-management' (it is the app's permanent id).")
    entry = re.search(r"^entrypoint:\n((?:[ \t]+.*\n?)+)", node, re.M)
    if not entry or not re.search(r"port:\s*80\b", entry.group(1)):
        fail("node.yaml: entrypoint.port must be 80 (the web service's container port).")
    if re.search(r"^\s*path:", entry.group(1), re.M):
        fail("node.yaml: entrypoint must have no path — a path turns the app into a node.")

    compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    if not re.search(r"^  web:", compose, re.M):
        fail("docker-compose.yml: the user-facing service must be called `web`.")
    if re.search(r'^\s*-\s*"?[\d.]*:?\$?\{?[\w:-]*\}?:\d+"?\s*$', compose, re.M):
        fail("docker-compose.yml: publish container ports only (\"80\"), never host:container.")
    if re.search(r"^\s*-\s*\.{1,2}/", compose, re.M):
        fail("docker-compose.yml: folder mounts do not exist on the platform — use a named volume.")
    for banned in ("container_name:", "networks:"):
        if banned in compose:
            fail(f"docker-compose.yml: WorkflowHub drops `{banned}` — remove it.")


def files() -> list[tuple[Path, str]]:
    found = []
    for name in INCLUDE:
        top = ROOT / name
        if top.is_file():
            found.append((top, name))
            continue
        for path in sorted(top.rglob("*")):
            rel = path.relative_to(ROOT)
            if path.is_dir() or any(part in SKIP_DIRS for part in rel.parts) or SKIP_FILES.search(path.name):
                continue
            found.append((path, rel.as_posix()))
    return found


def main() -> None:
    check_manifests()
    if not (ROOT / "frontend" / "package-lock.json").exists():
        fail("frontend/package-lock.json is missing — npm ci needs it.")
    for name in INCLUDE:
        if not (ROOT / name).exists():
            fail(f"{name} is missing.")
    if "--check" in sys.argv[1:]:
        print(f"Manifests OK: {len(files())} files would be packaged.")
        return
    ensure_env()
    entries = files()

    OUT.parent.mkdir(exist_ok=True)
    total = 0
    with zipfile.ZipFile(OUT, "w", zipfile.ZIP_DEFLATED) as zf:
        for path, arcname in entries:
            zf.write(path, arcname)
            total += path.stat().st_size
        zf.write(ENV_FILE, ".env")
    count = len(entries) + 1
    if count > MAX_FILES or total > MAX_BYTES:
        OUT.unlink()
        fail(f"{count} files / {total / 1e6:.1f} MB is over WorkflowHub's 10,000 files / 500 MB limit.")

    print(f"Built {OUT.relative_to(ROOT)}: {count} files, {total / 1e6:.2f} MB unpacked, "
          f"{OUT.stat().st_size / 1e6:.2f} MB zipped.")
    print("Upload it to WorkflowHub as an application.")


if __name__ == "__main__":
    main()
