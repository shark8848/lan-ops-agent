import asyncio
import json
from pathlib import Path
import re
import sqlite3
import sys
import time

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
import pytest

from lan_agent.core import Agent
from lan_agent.server import create_app
import lan_agent.server
from test_agent import ADMIN_TOKEN, AUTH, TOKEN, TestClient, settings


ADMIN = {"Authorization": f"Bearer {ADMIN_TOKEN}"}


def create_token(client, **overrides):
    policy = {"name": "Codex", "allowed_cidrs": ["127.0.0.1/32"], "permissions": ["read"]}
    response = client.post("/api/admin/tokens", headers=ADMIN, json={**policy, **overrides})
    assert response.status_code == 200, response.text
    return response.json()


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


def test_admin_separation_same_origin_and_default_ip_denial(tmp_path):
    with TestClient(create_app(settings(tmp_path, bootstrap_allowed_cidrs=[]), TOKEN, ADMIN_TOKEN)) as client:
        assert client.get("/api/v1/status", headers=AUTH).status_code == 403
        assert client.get("/api/admin/tokens", headers=AUTH).status_code == 401
        assert client.get("/api/v1/status", headers=ADMIN).status_code == 401
        assert client.post("/mcp", headers=ADMIN, json={}).status_code == 401
        assert client.post("/api/admin/session", headers={
            **ADMIN, "Origin": "https://evil.invalid",
        }).status_code == 403
        session = client.post("/api/admin/session", headers={**ADMIN, "Origin": "http://testserver"})
        assert session.status_code == 200 and session.json()["peer_ip"] == "127.0.0.1"
        assert "frame-ancestors 'none'" in session.headers["content-security-policy"]
        assert client.get("/api/admin/tokens").status_code == 401


def test_per_token_ip_permissions_update_and_revocation(tmp_path):
    cfg = settings(tmp_path, enable_exec=True)
    with TestClient(create_app(cfg, TOKEN, ADMIN_TOKEN)) as client:
        created = create_token(client, allowed_cidrs=[])
        headers = bearer(created["token"])
        assert client.get("/api/v1/status", headers=headers).status_code == 403
        update = {"name": "Codex", "allowed_cidrs": ["10.10.0.0/16"], "permissions": ["read"]}
        url = f"/api/admin/tokens/{created['id']}"
        assert client.put(url, headers=ADMIN, json=update).status_code == 200
        assert client.get("/api/v1/status", headers={
            **headers, "X-Forwarded-For": "10.10.0.1", "Forwarded": "for=10.10.0.1",
        }).status_code == 403
        update["allowed_cidrs"] = ["127.0.0.1"]
        assert client.put(url, headers=ADMIN, json=update).status_code == 200
        assert client.get("/api/v1/status", headers=headers).status_code == 200
        assert client.post("/api/v1/jobs", headers=headers, json={"argv": ["true"]}).status_code == 403
        assert client.post(url + "/revoke", headers=ADMIN).status_code == 200
        assert client.get("/api/v1/status", headers=headers).status_code == 401
        assert client.put(url, headers=ADMIN, json=update).status_code == 404
    with TestClient(create_app(cfg, TOKEN, ADMIN_TOKEN)) as restarted:
        assert restarted.get("/api/v1/status", headers=headers).status_code == 401


def test_invalid_policy_expiry_and_token_secret_storage(tmp_path):
    with TestClient(create_app(settings(tmp_path), TOKEN, ADMIN_TOKEN)) as client:
        for patch in (
            {"allowed_cidrs": ["not-an-ip"]}, {"permissions": ["admin"]}, {"name": " "},
            {"expires_at": -1},
        ):
            response = client.post("/api/admin/tokens", headers=ADMIN, json={"name": "Bad", **patch})
            assert response.status_code == 422
        assert client.post("/api/admin/tokens", headers=ADMIN, json={
            "name": "Expired", "expires_at": time.time() - 10,
        }).status_code == 400
        created = create_token(client, expires_at=time.time() + 60)
        listed = client.get("/api/admin/tokens", headers=ADMIN).text
        assert created["token"] not in listed and "token_hash" not in listed
        with sqlite3.connect(tmp_path / "state" / "jobs.sqlite3") as db:
            stored = db.execute("SELECT token_hash FROM access_tokens WHERE id=?", (created["id"],)).fetchone()[0]
            assert stored != created["token"] and len(stored) == 64
            db.execute("UPDATE access_tokens SET expires_at=? WHERE id=?", (time.time() - 1, created["id"]))
        assert client.get("/api/v1/status", headers=bearer(created["token"])).status_code == 401
        audit = client.get("/api/admin/audit", headers=ADMIN).text
        assert created["token"] not in audit and ADMIN_TOKEN not in audit
    assert created["token"] not in (tmp_path / "state" / "audit.jsonl").read_text()


@pytest.mark.parametrize("peer,cidr", [
    ("2001:db8::7", "2001:db8::/64"), ("::ffff:127.0.0.1", "127.0.0.1/32"),
])
def test_ipv6_and_mapped_ipv4(tmp_path, peer, cidr):
    with TestClient(
        create_app(settings(tmp_path), TOKEN, ADMIN_TOKEN), client=(peer, 50000)
    ) as client:
        created = create_token(client, allowed_cidrs=[cidr])
        assert client.get("/api/v1/status", headers=bearer(created["token"])).status_code == 200


def test_bootstrap_policy_persists_and_is_not_reset_on_restart(tmp_path):
    cfg = settings(tmp_path)
    with TestClient(create_app(cfg, TOKEN, ADMIN_TOKEN)) as client:
        assert client.post("/api/admin/tokens/bootstrap/revoke", headers=ADMIN).status_code == 200
    with TestClient(create_app(cfg, TOKEN, ADMIN_TOKEN)) as client:
        assert client.get("/api/v1/status", headers=AUTH).status_code == 401


async def test_mcp_scope_enforcement_and_job_audit_identity(tmp_path):
    app = create_app(settings(tmp_path, enable_exec=True), TOKEN, ADMIN_TOKEN)
    starlette = app.app.app
    async with starlette.router.lifespan_context(starlette):
        transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 51000))
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver", headers=ADMIN) as admin:
            created = (await admin.post("/api/admin/tokens", json={
                "name": "Read-only client", "allowed_cidrs": ["127.0.0.1"], "permissions": ["read"],
            })).json()
            async with httpx.AsyncClient(
                transport=transport, base_url="http://testserver", headers=bearer(created["token"])
            ) as client:
                async with streamable_http_client("http://testserver/mcp", http_client=client) as streams:
                    async with ClientSession(streams[0], streams[1]) as session:
                        await session.initialize()
                        denied = await session.call_tool("run_command", {"argv": ["true"]})
                        assert denied.isError
                        assert (await session.call_tool("system_status", {})).isError is False
                        assert (await admin.get("/api/admin/jobs")).json() == []
                        await admin.put(f"/api/admin/tokens/{created['id']}", json={
                            "name": "Authorized client", "allowed_cidrs": ["127.0.0.1"],
                            "permissions": ["read", "exec"],
                        })
                        result = await session.call_tool("run_command", {
                            "argv": [sys.executable, "-c", "print('managed-job')"],
                        })
                        assert not result.isError
                        job_id = json.loads(result.content[0].text)["id"]
                        async with asyncio.timeout(5):
                            while True:
                                job = (await admin.get(f"/api/admin/jobs/{job_id}")).json()
                                if job["status"] not in ("queued", "running"):
                                    break
                                await asyncio.sleep(0.01)
                        assert job["actor"] == created["id"] and job["peer_ip"] == "127.0.0.1"
                        assert job["output"] == "managed-job\n"
                        events = (await admin.get("/api/admin/audit", params={
                            "event": "job_finished", "actor": created["id"],
                        })).json()["items"]
                        assert len(events) == 1 and events[0]["details"]["job_id"] == job_id
                        calls = (await admin.get("/api/admin/audit", params={
                            "event": "mcp_tool_call", "actor": created["id"],
                        })).json()["items"]
                        assert any(
                            event["details"]["tool"] == "run_command" and not event["details"]["succeeded"]
                            for event in calls
                        )
                        assert any(
                            event["details"]["tool"] == "run_command" and event["details"]["succeeded"]
                            for event in calls
                        )
                        await admin.post(f"/api/admin/tokens/{created['id']}/revoke")
                        assert (await client.get("/api/v1/status")).status_code == 401
                        assert (await client.post("/mcp", json={
                            "jsonrpc": "2.0", "id": 99, "method": "tools/call",
                            "params": {"name": "system_status", "arguments": {}},
                        })).status_code == 401


def test_admin_job_monitor_cancel_and_audit_cursor(tmp_path):
    with TestClient(create_app(settings(tmp_path, enable_exec=True), TOKEN, ADMIN_TOKEN)) as client:
        job = client.post("/api/v1/jobs", headers=AUTH, json={
            "argv": [sys.executable, "-c", "import time; time.sleep(30)"],
        }).json()
        listing = client.get("/api/admin/jobs", headers=ADMIN).json()
        assert listing[0]["id"] == job["id"]
        assert client.post(f"/api/admin/jobs/{job['id']}/cancel", headers=ADMIN).status_code == 200
        for _ in range(100):
            result = client.get(f"/api/admin/jobs/{job['id']}", headers=ADMIN).json()
            if result["status"] == "cancelled":
                break
            time.sleep(0.01)
        assert result["status"] == "cancelled"
        for _ in range(3):
            create_token(client)
        page = client.get("/api/admin/audit", headers=ADMIN, params={"event": "token_created", "limit": 2}).json()
        assert len(page["items"]) == 2 and page["next_cursor"]
        next_page = client.get("/api/admin/audit", headers=ADMIN, params={
            "event": "token_created", "before": page["next_cursor"], "limit": 2,
        }).json()
        assert len(next_page["items"]) == 1
        assert next_page["items"][0]["id"] < page["next_cursor"]
        assert all(event["actor"] == "admin" for event in page["items"] + next_page["items"])


async def test_original_job_database_is_migrated_without_losing_output(tmp_path):
    state = tmp_path / "state"
    state.mkdir(mode=0o700)
    with sqlite3.connect(state / "jobs.sqlite3") as db:
        db.execute(
            "CREATE TABLE jobs (id TEXT PRIMARY KEY,created REAL,status TEXT,exit_code INTEGER,"
            "output BLOB,truncated INTEGER,error TEXT)"
        )
        db.execute("INSERT INTO jobs VALUES ('old',0,'succeeded',0,?,0,NULL)", (b"old-output",))
    agent = Agent(settings(tmp_path))
    try:
        assert agent.get_job("old")["output"] == "old-output"
        assert agent.get_job("old")["actor"] is None
    finally:
        await agent.close()


def test_same_origin_portal_assets_and_protected_admin_data(tmp_path):
    with TestClient(create_app(settings(tmp_path), TOKEN, ADMIN_TOKEN)) as client:
        response = client.get("/portal/")
        built = Path(lan_agent.server.__file__).with_name("portal_dist").joinpath("index.html").is_file()
        if not built:
            assert response.status_code == 503
            assert "npm ci" in response.json()["error"]
            return
        assert response.status_code == 200 and 'lang="zh-CN"' in response.text
        assert ADMIN_TOKEN not in response.text and TOKEN not in response.text
        assert "script-src 'self'" in response.headers["content-security-policy"]
        assets = re.findall(r'(?:src|href)="(/portal/assets/[^"]+)"', response.text)
        assert len(assets) >= 2
        for asset in assets:
            assert client.get(asset).status_code == 200
        assert client.get("/api/admin/jobs").status_code == 401
        assert client.post("/api/admin/tokens", json={"name": "untrusted"}).status_code == 401
