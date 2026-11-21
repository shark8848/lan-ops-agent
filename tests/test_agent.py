import asyncio
import base64
from functools import partial
import io
import json
import os
from pathlib import Path
import sqlite3
import stat
import sys
import time
import zipfile

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
import pytest
from starlette.testclient import TestClient as StarletteTestClient

from lan_agent.core import Agent, AgentError, AppProfile, Command, OUTPUT_LIMIT, Settings
from lan_agent.server import BODY_LIMIT, create_app, main


TOKEN = "test-token-not-for-real-deployments-123456"
ADMIN_TOKEN = "test-admin-not-for-real-deployments-789012"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
TestClient = partial(StarletteTestClient, client=("127.0.0.1", 50000))


def settings(tmp_path: Path, **overrides) -> Settings:
    values = {
        "workspace": tmp_path / "workspace", "state_dir": tmp_path / "state",
        "token_file": tmp_path / "token", "allowed_hosts": ["testserver"],
        "bootstrap_allowed_cidrs": ["127.0.0.1/32"],
    }
    return Settings.model_validate({**values, **overrides})


def zip_payload(entries: dict[str, str]) -> str:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, content in entries.items():
            archive.writestr(name, content)
    return base64.b64encode(buffer.getvalue()).decode()


async def finish(agent: Agent, job: dict) -> dict:
    async with asyncio.timeout(10):
        while True:
            result = agent.get_job(str(job["id"]))
            if result["status"] not in ("queued", "running"):
                return result
            await asyncio.sleep(0.01)


def test_auth_host_origin_and_tls(tmp_path):
    app = create_app(settings(tmp_path), TOKEN, ADMIN_TOKEN)
    with TestClient(app) as client:
        assert client.get("/api/v1/status").status_code == 401
        assert client.post("/mcp", json={}).status_code == 401
        assert client.get("/api/v1/status", headers={**AUTH, "Host": "evil.invalid"}).status_code == 400
        assert client.get("/api/v1/status", headers={**AUTH, "Origin": "http://testserver"}).status_code == 403
        response = client.get("/api/v1/status", headers=AUTH)
        assert response.status_code == 200
        assert response.json()["exec_enabled"] is False
        assert response.headers["cache-control"] == "no-store"
        assert client.post("/api/v1/jobs", headers=AUTH, json={"argv": ["true"]}).status_code == 403
        assert client.put(
            "/api/v1/file", headers=AUTH, json={"path": "a", "content_base64": ""}
        ).status_code == 403
        assert client.post(
            "/api/v1/releases", headers=AUTH,
            json={"app": "demo", "version": "v1", "archive_base64": ""},
        ).status_code == 403
    remote = create_app(settings(tmp_path / "remote", host="0.0.0.0"), TOKEN, ADMIN_TOKEN)
    with TestClient(remote) as client:
        assert client.get("/api/v1/status", headers=AUTH).status_code == 403
    remote_tls = create_app(settings(tmp_path / "tls", host="0.0.0.0"), TOKEN, ADMIN_TOKEN)
    with TestClient(remote_tls, base_url="https://testserver") as client:
        assert client.get("/api/v1/status", headers=AUTH).status_code == 200


def test_http_validation_limits_and_file_roundtrip(tmp_path):
    app = create_app(settings(tmp_path, enable_files_write=True), TOKEN, ADMIN_TOKEN)
    with TestClient(app, headers=AUTH) as client:
        assert client.post("/api/v1/jobs", content="{").status_code == 422
        assert client.post("/api/v1/jobs", json=[]).status_code == 400
        assert client.post("/api/v1/jobs", json={"argv": ["x"], "timeout": 0}).status_code == 422
        assert client.post("/api/v1/jobs", content=b"x" * (BODY_LIMIT + 1)).status_code == 413
        payload = base64.b64encode(b"abcdef").decode()
        assert client.put("/api/v1/file", json={"path": "a", "content_base64": payload}).status_code == 200
        response = client.get("/api/v1/file", params={"path": "a", "offset": 2, "limit": 2})
        assert response.json() == {"content_base64": "Y2Q=", "next_offset": 4, "has_more": True}
        assert client.get("/api/v1/file", params={"path": "../token"}).status_code == 403
        assert client.put("/api/v1/file", json={"path": "a", "content_base64": "!"}).status_code == 400
        assert client.get("/api/v1/file", params={"path": "a", "limit": 0}).status_code == 422
        (tmp_path / "workspace" / "escape").symlink_to(tmp_path)
        assert client.get("/api/v1/files", params={"path": "escape"}).status_code == 403


async def test_jobs_exit_output_limits_and_secret_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("LAN_AGENT_SECRET_TEST", "must-not-reach-child")
    agent = Agent(settings(tmp_path, enable_exec=True))
    try:
        job = await agent.submit(Command(argv=[
            sys.executable, "-c",
            "import os,sys; print(os.getenv('LAN_AGENT_SECRET_TEST')); print('err',file=sys.stderr); sys.exit(7)",
        ]))
        result = await finish(agent, job)
        assert result["status"] == "failed"
        assert result["exit_code"] == 7
        assert "None" in result["output"] and "err" in result["output"]
        loud = await agent.submit(Command(argv=[sys.executable, "-c", "print('x' * 2000000)"]))
        result = await finish(agent, loud)
        assert result["status"] == "succeeded"
        assert result["truncated"] is True
        assert len(result["output"].encode()) == OUTPUT_LIMIT
        missing = await agent.submit(Command(argv=["/no/such/executable"]))
        result = await finish(agent, missing)
        assert result["status"] == "failed" and result["error"]
    finally:
        await agent.close()


async def test_timeout_cancel_concurrency_and_shutdown(tmp_path):
    agent = Agent(settings(tmp_path, enable_exec=True, max_jobs=1))
    sleep = Command(argv=[sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        first = await agent.submit(sleep)
        with pytest.raises(AgentError, match="Concurrent"):
            await agent.submit(sleep)
        agent.cancel_job(str(first["id"]))
        assert (await finish(agent, first))["status"] == "cancelled"
        timeout = await agent.submit(sleep.model_copy(update={"timeout": 1}))
        assert (await finish(agent, timeout))["status"] == "timed_out"
        final = await agent.submit(sleep)
        await asyncio.sleep(0.05)
    finally:
        await agent.close()
    db = sqlite3.connect(tmp_path / "state" / "jobs.sqlite3")
    try:
        assert db.execute("SELECT status FROM jobs WHERE id=?", (final["id"],)).fetchone()[0] == "cancelled"
    finally:
        db.close()


async def test_timeout_terminates_child_process_group(tmp_path):
    agent = Agent(settings(tmp_path, enable_exec=True))
    marker = tmp_path / "workspace" / "child-survived"
    child_code = f"import time,pathlib; time.sleep(2); pathlib.Path({str(marker)!r}).touch()"
    parent_code = f"import subprocess,sys,time; subprocess.Popen([sys.executable,'-c',{child_code!r}]); time.sleep(30)"
    try:
        job = await agent.submit(Command(argv=[sys.executable, "-c", parent_code], timeout=1))
        assert (await finish(agent, job))["status"] == "timed_out"
        await asyncio.sleep(1.3)
        assert not marker.exists()
    finally:
        await agent.close()


async def test_job_restart_marks_interrupted_and_preserves_results(tmp_path):
    cfg = settings(tmp_path, enable_exec=True)
    agent = Agent(cfg)
    job = await agent.submit(Command(argv=[sys.executable, "-c", "print('persistent')"]))
    await finish(agent, job)
    await agent.close()
    db = sqlite3.connect(tmp_path / "state" / "jobs.sqlite3")
    db.execute(
        "INSERT INTO jobs(id,created,status,output,truncated) VALUES ('interrupted-test',?,'running',?,0)",
        (time.time(), b""),
    )
    db.commit()
    db.close()
    restarted = Agent(cfg)
    try:
        assert restarted.get_job(str(job["id"]))["output"] == "persistent\n"
        assert restarted.get_job("interrupted-test")["status"] == "interrupted"
    finally:
        await restarted.close()


def profile() -> AppProfile:
    return AppProfile(
        restart=[sys.executable, "-c", "pass"],
        health=[sys.executable, "-c", "from pathlib import Path; assert Path('current/healthy').exists()"],
        stop=[sys.executable, "-c", "from pathlib import Path; Path('stopped').touch()"],
    )


async def test_deploy_activate_rollback_and_first_install_failure(tmp_path):
    agent = Agent(settings(tmp_path, enable_deploy=True, apps={"demo": profile(), "new": profile()}))
    try:
        agent.stage_release("demo", "v1", zip_payload({"healthy": "yes"}))
        assert (await agent.activate_release("demo", "v1"))["previous"] is None
        agent.stage_release("demo", "v2", zip_payload({"healthy": "yes", "version": "2"}))
        assert (await agent.activate_release("demo", "v2"))["previous"] == "v1"
        assert (await agent.activate_release("demo", "v1"))["previous"] == "v2"
        agent.stage_release("demo", "bad", zip_payload({"broken": "yes"}))
        with pytest.raises(AgentError, match="previous state restored"):
            await agent.activate_release("demo", "bad")
        directory = agent.app_dir("demo")
        assert (directory / "current").resolve().name == "v1"
        assert not (directory / "pending.json").exists()
        agent.stage_release("new", "bad", zip_payload({"broken": "yes"}))
        with pytest.raises(AgentError, match="previous state restored"):
            await agent.activate_release("new", "bad")
        assert not (agent.app_dir("new") / "current").exists()
        assert (agent.app_dir("new") / "stopped").exists()
    finally:
        await agent.close()


async def test_zip_traversal_symlink_bomb_and_immutable_versions(tmp_path):
    agent = Agent(settings(tmp_path, enable_deploy=True, apps={"demo": profile()}))
    try:
        for name in ("../escape", "/absolute", "dir/../../escape"):
            with pytest.raises(AgentError, match="unsafe"):
                agent.stage_release("demo", "bad", zip_payload({name: "bad"}))
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            info = zipfile.ZipInfo("link")
            info.create_system = 3
            info.external_attr = (stat.S_IFLNK | 0o777) << 16
            archive.writestr(info, "/etc/passwd")
        with pytest.raises(AgentError, match="unsafe"):
            agent.stage_release("demo", "link", base64.b64encode(buffer.getvalue()).decode())
        compressed = io.BytesIO()
        with zipfile.ZipFile(compressed, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("large", b"x" * (33 * 1024 * 1024))
        with pytest.raises(AgentError, match="expanded"):
            agent.stage_release("demo", "large", base64.b64encode(compressed.getvalue()).decode())
        agent.stage_release("demo", "v1", zip_payload({"healthy": "yes"}))
        with pytest.raises(AgentError, match="immutable"):
            agent.stage_release("demo", "v1", zip_payload({"healthy": "new"}))
        assert not list((agent.app_dir("demo") / "releases").glob(".staging-*"))
    finally:
        await agent.close()


async def test_failed_rollback_and_interrupted_deploy_are_explicit(tmp_path):
    bad = profile().model_copy(update={"stop": [sys.executable, "-c", "raise SystemExit(2)"]})
    agent = Agent(settings(tmp_path, enable_deploy=True, apps={"demo": bad}))
    try:
        agent.stage_release("demo", "v1", zip_payload({"broken": "yes"}))
        with pytest.raises(AgentError, match="rollback failed"):
            await agent.activate_release("demo", "v1")
        assert (agent.app_dir("demo") / "pending.json").exists()
        with pytest.raises(AgentError, match="local recovery"):
            await agent.activate_release("demo", "v1")
    finally:
        await agent.close()


async def test_disconnected_caller_does_not_cancel_deployment(tmp_path):
    slow = profile().model_copy(update={"restart": [sys.executable, "-c", "import time; time.sleep(0.2)"]})
    agent = Agent(settings(tmp_path, enable_deploy=True, apps={"demo": slow}))
    try:
        agent.stage_release("demo", "v1", zip_payload({"healthy": "yes"}))
        caller = asyncio.create_task(agent.activate_release("demo", "v1"))
        await asyncio.sleep(0.05)
        caller.cancel()
        with pytest.raises(asyncio.CancelledError):
            await caller
        await asyncio.gather(*agent.active_deployments)
        assert (agent.app_dir("demo") / "current").resolve().name == "v1"
        assert not (agent.app_dir("demo") / "pending.json").exists()
    finally:
        await agent.close()


async def test_official_mcp_client_and_http_share_jobs(tmp_path):
    app = create_app(settings(tmp_path, enable_exec=True), TOKEN, ADMIN_TOKEN)
    starlette = app.app.app
    async with starlette.router.lifespan_context(starlette):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 50000)),
            base_url="http://testserver", headers=AUTH
        ) as client:
            async with streamable_http_client("http://testserver/mcp", http_client=client) as streams:
                async with ClientSession(streams[0], streams[1]) as session:
                    await session.initialize()
                    tools = await session.list_tools()
                    assert "run_command" in {tool.name for tool in tools.tools}
                    response = await session.call_tool(
                        "run_command", {"argv": [sys.executable, "-c", "print('via-mcp')"]}
                    )
                    assert not response.isError
                    job = json.loads(response.content[0].text)
                    async with asyncio.timeout(5):
                        while True:
                            result = (await client.get(f"/api/v1/jobs/{job['id']}")).json()
                            if result["status"] not in ("running", "queued"):
                                break
                            await asyncio.sleep(0.01)
                    assert result["status"] == "succeeded" and result["output"] == "via-mcp\n"
                    error = await session.call_tool("get_job", {"job_id": "missing"})
                    assert error.isError


def test_read_only_mcp_omits_mutating_tools(tmp_path):
    with TestClient(create_app(settings(tmp_path), TOKEN, ADMIN_TOKEN), headers={
        **AUTH, "Accept": "application/json, text/event-stream",
    }) as client:
        response = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}})
        assert response.status_code == 200
        names = {tool["name"] for tool in response.json()["result"]["tools"]}
        assert names == {"system_status", "list_files", "read_file", "list_jobs", "get_job"}


async def test_audit_excludes_command_arguments_and_file_content(tmp_path):
    agent = Agent(settings(tmp_path, enable_exec=True, enable_files_write=True))
    secret = "sensitive-value-do-not-log"
    try:
        job = await agent.submit(Command(argv=[sys.executable, "-c", f"print({secret!r})"]))
        await finish(agent, job)
        agent.write_file("secret", base64.b64encode(secret.encode()).decode())
    finally:
        await agent.close()
    audit = (tmp_path / "state" / "audit.jsonl").read_text()
    assert secret not in audit
    assert "job_submitted" in audit and "job_finished" in audit and "write_file" in audit


def test_cli_refuses_root(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["lan-agent", "--config", str(tmp_path / "unused")])
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    previous_umask = os.umask(0o077)
    try:
        with pytest.raises(SystemExit) as exc:
            main()
        assert exc.value.code == 2
        assert "Refusing to run as root" in capsys.readouterr().err
    finally:
        os.umask(previous_umask)


def test_cli_requires_tls_and_private_token_then_starts_single_worker(tmp_path, monkeypatch, capsys):
    config = tmp_path / "config.toml"
    token = tmp_path / "token"
    token.write_text(TOKEN)
    token.chmod(0o600)
    admin = tmp_path / "admin-token"
    admin.write_text(ADMIN_TOKEN)
    admin.chmod(0o600)
    base = (
        f'workspace = "{tmp_path}/workspace"\nstate_dir = "{tmp_path}/state"\n'
        f'token_file = "{token}"\nhost = "0.0.0.0"\nallowed_hosts = ["testserver"]\n'
        f'admin_token_file = "{admin}"\nbootstrap_allowed_cidrs = ["127.0.0.1/32"]\n'
    )
    config.write_text(base)
    monkeypatch.setattr(sys, "argv", ["lan-agent", "--config", str(config)])
    monkeypatch.setattr(os, "geteuid", lambda: 12345)
    previous_umask = os.umask(0o077)
    calls = []

    def fake_run(app, **kwargs):
        calls.append(kwargs)
        with TestClient(app, base_url="https://testserver", headers=AUTH) as client:
            assert client.get("/api/v1/status").status_code == 200

    monkeypatch.setattr("lan_agent.server.uvicorn.run", fake_run)
    try:
        with pytest.raises(SystemExit):
            main()
        assert "require tls_cert and tls_key" in capsys.readouterr().err
        config.write_text(base + 'tls_cert = "/placeholder/cert"\ntls_key = "/placeholder/key"\n')
        token.chmod(0o644)
        with pytest.raises(SystemExit):
            main()
        assert "mode 0600" in capsys.readouterr().err
        token.chmod(0o600)
        main()
        assert calls[0]["workers"] == 1
        assert calls[0]["proxy_headers"] is False
        assert calls[0]["ssl_certfile"] == "/placeholder/cert"
    finally:
        os.umask(previous_umask)
