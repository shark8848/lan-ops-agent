import asyncio
from collections import namedtuple
from pathlib import Path
import time

import httpx
import pytest
from pydantic import ValidationError

from lan_agent.core import Agent
from lan_agent.monitoring import LinuxSampler, Monitor, MonitorConfig, byte_rates, cpu_percent, docker_snapshot
from lan_agent.server import create_app
from test_agent import ADMIN_TOKEN, AUTH, TOKEN, TestClient, settings
from test_portal import ADMIN


def test_counter_rates_exclude_guest_and_reset_correctly():
    assert cpu_percent(None, {"idle": 10}) is None
    assert cpu_percent(
        {"user": 100, "nice": 0, "idle": 100, "iowait": 20, "guest": 50},
        {"user": 120, "nice": 0, "idle": 170, "iowait": 30, "guest": 70},
    ) == 20
    assert cpu_percent({"user": 100}, {"user": 90}) is None
    assert byte_rates(None, 10, 1024, 512) == (None, None)
    assert byte_rates((10, 100, 200), 12, 1100, 700) == (500, 250)
    assert byte_rates((10, 100, 200), 12, 50, 700) == (None, None)
    assert byte_rates((10, 100, 200), 10, 1100, 700) == (None, None)


def test_network_hotplug_and_interface_selection(monkeypatch):
    Counter = namedtuple("Counter", "bytes_recv bytes_sent errin errout dropin dropout")
    counters = {"eth0": Counter(1000, 500, 1, 2, 3, 4)}
    monkeypatch.setattr("lan_agent.monitoring.psutil.net_io_counters", lambda **kwargs: counters.copy())
    monkeypatch.setattr("lan_agent.monitoring.psutil.net_if_stats", lambda: {})
    clock = iter([10, 12, 14, 16])
    monkeypatch.setattr("lan_agent.monitoring.time.monotonic", lambda: next(clock))
    sampler = LinuxSampler()
    assert sampler.network(["eth0"])["items"][0]["rx_per_second"] is None
    counters["eth0"] = Counter(3000, 1500, 1, 2, 3, 4)
    row = sampler.network(["eth0", "missing"])["items"]
    assert row[0]["rx_per_second"] == 1000 and row[0]["tx_per_second"] == 500
    assert row[0]["errors"] == 3 and row[0]["drops"] == 7
    assert row[1]["error"] == "Interface does not exist"
    counters.clear()
    assert sampler.network([])["items"] == []
    counters["eth0"] = Counter(3000, 1500, 0, 0, 0, 0)
    assert sampler.network(["eth0"])["items"][0]["rx_per_second"] is None


@pytest.mark.parametrize("patch", [
    {"enabled": ["root"]}, {"interval_seconds": 1}, {"interval_seconds": 61},
    {"disk_paths": ["relative"]}, {"interfaces": ["eth0; ls"]}, {"enabled": ["cpu", "cpu"]},
])
def test_config_bounds(patch):
    with pytest.raises(ValidationError):
        MonitorConfig(**patch)


def test_admin_only_persistent_monitoring_config_and_audit(tmp_path):
    cfg = settings(tmp_path)
    desired = {"enabled": ["memory"], "interval_seconds": 2, "disk_paths": ["/"], "interfaces": []}
    with TestClient(create_app(cfg, TOKEN, ADMIN_TOKEN)) as client:
        assert client.get("/api/admin/monitoring").status_code == 401
        assert client.get("/api/admin/monitoring", headers=AUTH).status_code == 401
        assert client.put("/api/admin/monitoring/config", headers=AUTH, json=desired).status_code == 401
        assert client.put("/api/admin/monitoring/config", headers=ADMIN, json={"interval_seconds": 0}).status_code == 422
        assert client.put("/api/admin/monitoring/config", headers=ADMIN, json=desired).json() == desired
        for _ in range(100):
            snapshot = client.get("/api/admin/monitoring", headers=ADMIN).json()
            if snapshot["sample"]:
                break
            time.sleep(.01)
        assert snapshot["sample"]["memory"]["data"]["total"] > 0
        assert snapshot["sample"]["cpu"]["status"] == "disabled"
        assert snapshot["sample"]["docker"]["status"] == "disabled"
        events = client.get("/api/admin/audit", headers=ADMIN, params={"event": "monitoring_config_updated"}).json()
        assert events["items"][0]["actor"] == "admin"
    with TestClient(create_app(cfg, TOKEN, ADMIN_TOKEN)) as client:
        assert client.get("/api/admin/monitoring", headers=ADMIN).json()["config"] == desired


async def test_disabled_collectors_never_run_and_errors_are_isolated(tmp_path, monkeypatch):
    agent = Agent(settings(tmp_path, docker_socket=tmp_path / "missing.sock"))
    monitor = Monitor(agent)
    try:
        def forbidden():
            raise AssertionError("Disabled CPU collector ran")
        sampler = LinuxSampler()
        monkeypatch.setattr(sampler, "cpu", forbidden)
        result = await monitor.sample(MonitorConfig(enabled=["memory", "docker", "disks"], disk_paths=["/does-not-exist-monitor"]), sampler)
        assert result["cpu"]["status"] == "disabled"
        assert result["memory"]["status"] == "ok"
        assert result["docker"]["status"] == "error"
        assert "unavailable" in result["docker"]["error"]
        assert result["disks"]["data"]["items"][0]["total"] is None
        assert result["disks"]["data"]["items"][0]["error"]
    finally:
        await agent.close()


async def test_sampling_reconfiguration_discards_inflight_and_stops_when_disabled(tmp_path, monkeypatch):
    agent = Agent(settings(tmp_path))
    monitor = Monitor(agent)
    entered, release = asyncio.Event(), asyncio.Event()
    calls = []
    async def slow_sample(config, sampler):
        calls.append(config.enabled)
        entered.set()
        await release.wait()
        return {"finished_at": 1, "started_at": 1}
    monkeypatch.setattr(monitor, "sample", slow_sample)
    try:
        monitor.start()
        await asyncio.wait_for(entered.wait(), 2)
        monitor.update(MonitorConfig(enabled=[]))
        release.set()
        await asyncio.sleep(.05)
        assert monitor.snapshot()["sample"] is None
        assert monitor.snapshot()["history"] == []
        assert len(calls) == 1
    finally:
        await monitor.close()
        await agent.close()


async def test_history_is_bounded_and_metric_errors_are_transition_audited(tmp_path, monkeypatch):
    agent = Agent(settings(tmp_path))
    monitor = Monitor(agent)
    samples = 0
    async def fast_sample(config, sampler):
        nonlocal samples
        samples += 1
        monitor.wake.set()
        result = {key: {"status": "disabled", "data": None, "error": None}
                  for key in ("cpu", "memory", "disks", "network", "docker")}
        result["cpu"] = {"status": "error", "data": None, "error": "no stat access"}
        result.update(started_at=time.time(), finished_at=time.time())
        if samples == 65:
            monitor.stopping = True
        return result
    monkeypatch.setattr(monitor, "sample", fast_sample)
    try:
        monitor.start()
        await asyncio.wait_for(monitor.task, 2)
        assert len(monitor.history) == 60
        assert len(agent.list_audit(event="monitoring_error")["items"]) == 1
    finally:
        await monitor.close()
        await agent.close()


async def test_docker_read_only_stats_limit_and_partial_permission_error(monkeypatch):
    monkeypatch.setattr(Path, "is_socket", lambda path: True)
    requests = []
    async def handler(request):
        requests.append((request.method, request.url.path, request.url.query))
        if request.url.path == "/version":
            return httpx.Response(200, json={"ApiVersion": "1.45", "Version": "26.0"})
        if request.url.path.endswith("/containers/json"):
            return httpx.Response(200, json=[
                {"Id": f"{index:064x}", "Names": [f"/app-{index}"], "Image": "demo:latest",
                 "State": "running", "Status": "Up"} for index in range(22)
            ])
        if request.url.path.split("/")[-2] == f"{1:064x}":
            return httpx.Response(403, json={"message": "access denied"})
        return httpx.Response(200, json={
            "cpu_stats": {"cpu_usage": {"total_usage": 200}, "system_cpu_usage": 2000, "online_cpus": 4},
            "precpu_stats": {"cpu_usage": {"total_usage": 100}, "system_cpu_usage": 1000},
            "memory_stats": {"usage": 2048, "limit": 4096, "stats": {"inactive_file": 512}},
        })
    monkeypatch.setattr("lan_agent.monitoring.httpx.AsyncHTTPTransport", lambda **kwargs: httpx.MockTransport(handler))
    result = await docker_snapshot(Path("/fake.sock"))
    assert result["total"] == 22 and result["limited"] is True and len(result["items"]) == 20
    assert result["items"][0]["cpu_percent"] == 40
    assert result["items"][0]["memory_used"] == 1536
    assert result["items"][1]["error"] and result["items"][1]["cpu_percent"] is None
    assert all(method == "GET" for method, _, _ in requests)
    assert len(requests) == 22


async def test_docker_daemon_permission_denial_is_explicit(monkeypatch, tmp_path):
    monkeypatch.setattr(Path, "is_socket", lambda path: True)
    monkeypatch.setattr("lan_agent.monitoring.httpx.AsyncHTTPTransport", lambda **kwargs:
                        httpx.MockTransport(lambda request: httpx.Response(403, json={"message": "denied"})))
    agent = Agent(settings(tmp_path))
    try:
        result = await Monitor(agent).sample(MonitorConfig(enabled=["docker"]), LinuxSampler())
        assert result["docker"]["status"] == "error"
        assert "403" in result["docker"]["error"]
    finally:
        await agent.close()
