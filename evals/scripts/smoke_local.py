"""Verify the built UI and local API against a new disposable runtime. No network."""
import os
import re
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from fastapi.testclient import TestClient


def check():
    with tempfile.TemporaryDirectory(prefix="xunlian-smoke-") as tmp:
        os.environ.update(SPORT_AGENT_RUNTIME_DIR=tmp, SPORT_AGENT_CONFIG_FILE=str(Path(tmp) / "no.env"))
        for key in ("SPORT_AGENT_DB", "SPORT_AGENT_WIKI_DB", "DASHSCOPE_API_KEY", "SPORT_AGENT_INVITE_ONLY"):
            os.environ.pop(key, None)
        from backend.app.main import app
        with TestClient(app) as client:
            health = client.get("/api/health")
            assert health.status_code == 200 and health.json()["status"] == "ok"
            home = client.get("/")
            assets = re.findall(r'(?:href|src)="(/assets/[^"]+)"', home.text)
            assert home.status_code == 200 and any(path.endswith(".js") for path in assets)
            assert all(client.get(asset).status_code == 200 for asset in assets)
            admin = client.get("/admin")
            assert admin.status_code == 200
            for page in (home, admin):
                assert "<title>循练</title>" in page.text
                assert re.search(r'<link\b[^>]*rel="icon"[^>]*href="/assets/fittrace-mark\.svg"', page.text)
            icon = client.get("/assets/fittrace-mark.svg")
            assert icon.status_code == 200 and icon.headers["content-type"].startswith("image/svg+xml")
            assert ET.fromstring(icon.content).tag == "{http://www.w3.org/2000/svg}svg"
            assert client.get("/api/admin/evaluation-cases").status_code in (401, 403)
            client.post("/api/auth/register", json={
                "username": "local-smoke", "password": "temporary-local-test-only"
            }).raise_for_status()
            assert (Path(tmp) / "state.sqlite3").is_file()
            assert client.get("/api/admin/evaluation-cases").json()["cases"]
            assert client.get("/api/admin/intent-benchmark").json()["case_count"] > 0
            for mode in ("rag", "wiki"):
                assert client.get("/api/admin/knowledge", params={"mode": mode}).json()["documents"]
            assert (Path(tmp) / "knowledge-wiki.sqlite3").is_file()
    print("Local UI, assets, authentication, baseline cases, benchmark, RAG and Wiki passed.")


if __name__ == "__main__":
    check()
