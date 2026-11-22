from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import Callable
import json
from pathlib import Path
import re
import time
from typing import Literal

import httpx
import psutil
from pydantic import BaseModel, ConfigDict, Field, field_validator

from .core import Agent


Metric = Literal["cpu", "memory", "disks", "network", "docker"]
METRICS: tuple[Metric, ...] = ("cpu", "memory", "disks", "network", "docker")


class MonitorConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: list[Metric] = Field(default_factory=lambda: ["cpu", "memory", "disks", "network"], max_length=5)
    interval_seconds: int = Field(default=5, ge=2, le=60)
    disk_paths: list[str] = Field(default_factory=lambda: ["/"], max_length=16)
    interfaces: list[str] = Field(default_factory=list, max_length=32)

    @field_validator("enabled", "disk_paths", "interfaces")
    @classmethod
    def unique(cls, values: list[str]) -> list[str]:
        if len(values) != len(set(values)):
            raise ValueError("Duplicate selections are not allowed")
        return values

    @field_validator("disk_paths")
    @classmethod
    def absolute_paths(cls, values: list[str]) -> list[str]:
        if any(not value.startswith("/") or "\0" in value or len(value) > 4096 for value in values):
            raise ValueError("Disk paths must be absolute Linux paths")
        return values

    @field_validator("interfaces")
    @classmethod
    def interface_names(cls, values: list[str]) -> list[str]:
        if any(not re.fullmatch(r"[A-Za-z0-9_.:@-]{1,64}", value) for value in values):
            raise ValueError("Invalid network interface name")
        return values


def cpu_percent(previous: dict[str, float] | None, current: dict[str, float]) -> float | None:
    if previous is None:
        return None
    # guest/guest_nice are already included in Linux user/nice counters.
    fields = [key for key in current if key not in ("guest", "guest_nice")]
    deltas = {key: current[key] - previous.get(key, current[key]) for key in fields}
    total = sum(deltas.values())
    if total <= 0 or any(value < 0 for value in deltas.values()):
        return None
    idle = deltas.get("idle", 0) + deltas.get("iowait", 0)
    return max(0, min(100, 100 * (total - idle) / total))


def byte_rates(
    previous: tuple[float, int, int] | None, now: float, received: int, sent: int,
) -> tuple[float | None, float | None]:
    if previous is None or now <= previous[0] or received < previous[1] or sent < previous[2]:
        return None, None
    elapsed = now - previous[0]
    return (received - previous[1]) / elapsed, (sent - previous[2]) / elapsed


class LinuxSampler:
    def __init__(self):
        self.previous_cpu: dict[str, float] | None = None
        self.previous_network: dict[str, tuple[float, int, int]] = {}

    def cpu(self) -> dict[str, object]:
        current = psutil.cpu_times()._asdict()
        percent = cpu_percent(self.previous_cpu, current)
        self.previous_cpu = current
        return {"percent": percent, "logical_cpus": psutil.cpu_count(), "load_average": list(psutil.getloadavg())}

    def memory(self) -> dict[str, object]:
        memory = psutil.virtual_memory()
        swap = psutil.swap_memory()
        return {
            "total": memory.total, "available": memory.available,
            "used": memory.total - memory.available, "percent": memory.percent,
            "swap_total": swap.total, "swap_used": swap.used, "swap_percent": swap.percent,
        }

    def disks(self, paths: list[str]) -> dict[str, object]:
        rows = []
        for path in paths:
            try:
                usage = psutil.disk_usage(path)
                rows.append({"path": path, **usage._asdict(), "error": None})
            except OSError as exc:
                rows.append({"path": path, "total": None, "used": None, "free": None,
                             "percent": None, "error": str(exc)})
        return {"items": rows}

    def network(self, selected: list[str]) -> dict[str, object]:
        now = time.monotonic()
        counters = psutil.net_io_counters(pernic=True, nowrap=False)
        states = psutil.net_if_stats()
        names = selected or sorted(counters)
        rows = []
        next_previous = {}
        for name in names:
            counter = counters.get(name)
            if counter is None:
                rows.append({"name": name, "error": "Interface does not exist", "rx_bytes": None,
                             "tx_bytes": None, "rx_per_second": None, "tx_per_second": None,
                             "is_up": None, "errors": None, "drops": None})
                continue
            rx, tx = byte_rates(self.previous_network.get(name), now, counter.bytes_recv, counter.bytes_sent)
            next_previous[name] = (now, counter.bytes_recv, counter.bytes_sent)
            state = states.get(name)
            rows.append({
                "name": name, "error": None, "rx_bytes": counter.bytes_recv, "tx_bytes": counter.bytes_sent,
                "rx_per_second": rx, "tx_per_second": tx, "is_up": state.isup if state else None,
                "errors": counter.errin + counter.errout, "drops": counter.dropin + counter.dropout,
            })
        self.previous_network = next_previous
        return {"items": rows}


class DockerContainer(BaseModel):
    Id: str
    Names: list[str]
    Image: str
    State: str
    Status: str


class DockerCounter(BaseModel):
    total_usage: int
    percpu_usage: list[int] | None = None


class DockerCPU(BaseModel):
    cpu_usage: DockerCounter
    system_cpu_usage: int | None = None
    online_cpus: int | None = None


class DockerMemory(BaseModel):
    usage: int | None = None
    limit: int | None = None
    stats: dict[str, int] = Field(default_factory=dict)


class DockerStats(BaseModel):
    cpu_stats: DockerCPU
    precpu_stats: DockerCPU | None = None
    memory_stats: DockerMemory


async def docker_snapshot(socket_path: Path) -> dict[str, object]:
    if not socket_path.is_socket():
        raise OSError(f"Docker socket is unavailable: {socket_path}")
    transport = httpx.AsyncHTTPTransport(uds=str(socket_path))
    async with httpx.AsyncClient(transport=transport, base_url="http://docker", timeout=2, trust_env=False) as client:
        async def get(path: str) -> object:
            async with client.stream("GET", path) as response:
                response.raise_for_status()
                content = bytearray()
                async for chunk in response.aiter_bytes():
                    content.extend(chunk)
                    if len(content) > 2 * 1024 * 1024:
                        raise ValueError("Docker response exceeds 2 MiB")
                return json.loads(content)

        version = await get("/version")
        if not isinstance(version, dict) or not re.fullmatch(r"1\.\d{1,3}", str(version.get("ApiVersion", ""))):
            raise ValueError("Docker returned an invalid API version")
        prefix = f"/v{version['ApiVersion']}"
        listing = await get(prefix + "/containers/json?all=1")
        if not isinstance(listing, list):
            raise ValueError("Docker returned an invalid container list")
        containers = [DockerContainer.model_validate(row) for row in listing]
        containers.sort(key=lambda row: (row.State != "running", row.Id))
        semaphore = asyncio.Semaphore(4)

        async def collect(container: DockerContainer) -> dict[str, object]:
            row: dict[str, object] = {
                "id": container.Id[:12], "name": ", ".join(name.lstrip("/") for name in container.Names),
                "image": container.Image, "state": container.State, "status": container.Status,
                "cpu_percent": None, "memory_used": None, "memory_limit": None, "error": None,
            }
            if container.State != "running":
                return row
            if not re.fullmatch(r"[a-f0-9]{12,64}", container.Id):
                raise ValueError("Docker returned an invalid container ID")
            async with semaphore:
                try:
                    stats = DockerStats.model_validate(
                        await get(f"{prefix}/containers/{container.Id}/stats?stream=false")
                    )
                    current, previous = stats.cpu_stats, stats.precpu_stats
                    if previous and current.system_cpu_usage is not None and previous.system_cpu_usage is not None:
                        system_delta = current.system_cpu_usage - previous.system_cpu_usage
                        cpu_delta = current.cpu_usage.total_usage - previous.cpu_usage.total_usage
                        cores = current.online_cpus or len(current.cpu_usage.percpu_usage or [])
                        if system_delta > 0 and cpu_delta >= 0 and cores > 0:
                            row["cpu_percent"] = 100 * cpu_delta / system_delta * cores
                    memory = stats.memory_stats
                    cache = memory.stats.get("inactive_file", memory.stats.get("total_inactive_file", 0))
                    row["memory_used"] = max(0, memory.usage - cache) if memory.usage is not None else None
                    row["memory_limit"] = memory.limit
                except (httpx.HTTPError, ValueError) as exc:
                    row["error"] = str(exc)
            return row

        rows = await asyncio.gather(*(collect(container) for container in containers[:20]))
        return {
            "version": str(version.get("Version", "unknown")), "total": len(containers),
            "running": sum(container.State == "running" for container in containers),
            "limited": len(containers) > 20, "items": rows,
        }


class Monitor:
    def __init__(self, agent: Agent):
        self.agent = agent
        self.config = MonitorConfig()
        self.revision = 0
        self.sampler = LinuxSampler()
        self.wake = asyncio.Event()
        self.stopping = False
        self.task: asyncio.Task[None] | None = None
        self.latest: dict[str, object] | None = None
        self.history: deque[dict[str, object]] = deque(maxlen=60)
        self.errors: dict[str, str | None] = {}

    def start(self) -> None:
        self.agent.db.execute("CREATE TABLE IF NOT EXISTS monitoring_config (id INTEGER PRIMARY KEY CHECK(id=1), config TEXT NOT NULL)")
        row = self.agent.db.execute("SELECT config FROM monitoring_config WHERE id=1").fetchone()
        if row:
            self.config = MonitorConfig.model_validate_json(row["config"])
        self.task = asyncio.create_task(self.run())

    def update(self, config: MonitorConfig) -> dict[str, object]:
        self.agent.db.execute(
            "INSERT INTO monitoring_config VALUES (1,?) ON CONFLICT(id) DO UPDATE SET config=excluded.config",
            (config.model_dump_json(),),
        )
        self.agent.db.commit()
        self.config = config
        self.revision += 1
        self.latest = None
        self.history.clear()
        self.errors.clear()
        self.wake.set()
        self.agent.audit("monitoring_config_updated", config=config.model_dump())
        return config.model_dump()

    def snapshot(self) -> dict[str, object]:
        collector_error = None
        if self.task and self.task.done() and not self.task.cancelled():
            failure = self.task.exception()
            if failure:
                collector_error = f"Monitoring stopped: {type(failure).__name__}; inspect Agent logs"
        return {
            "config": self.config.model_dump(), "sample": self.latest,
            "collector_error": collector_error,
            "history": list(self.history),
            "stale": self.latest is not None and time.time() - float(self.latest["finished_at"]) > self.config.interval_seconds * 2 + 12,
        }

    async def sample(self, config: MonitorConfig, sampler: LinuxSampler) -> dict[str, object]:
        result: dict[str, object] = {"started_at": time.time()}
        methods: dict[str, Callable[[], dict[str, object]]] = {
            "cpu": sampler.cpu, "memory": sampler.memory,
            "disks": lambda: sampler.disks(config.disk_paths),
            "network": lambda: sampler.network(config.interfaces),
        }
        for metric in METRICS:
            if metric not in config.enabled:
                result[metric] = {"status": "disabled", "data": None, "error": None}
                continue
            try:
                if metric == "docker":
                    async with asyncio.timeout(8):
                        data = await docker_snapshot(self.agent.settings.docker_socket.expanduser())
                else:
                    data = await asyncio.to_thread(methods[metric])
                result[metric] = {"status": "ok", "data": data, "error": None}
            except (OSError, ValueError, psutil.Error, httpx.HTTPError, TimeoutError) as exc:
                result[metric] = {"status": "error", "data": None, "error": str(exc) or type(exc).__name__}
        result["finished_at"] = time.time()
        return result

    async def run(self) -> None:
        sampled_revision = -1
        while not self.stopping:
            self.wake.clear()
            revision = self.revision
            if revision != sampled_revision:
                self.sampler = LinuxSampler()
                sampled_revision = revision
            config = self.config.model_copy(deep=True)
            started = time.monotonic()
            if config.enabled:
                sample = await self.sample(config, self.sampler)
                if revision != self.revision or self.stopping:
                    continue
                self.latest = sample
                trend: dict[str, object] = {"time": sample["finished_at"], "cpu": None, "memory": None}
                for metric in METRICS:
                    block = sample[metric]
                    assert isinstance(block, dict)
                    data = block["data"]
                    error = block["error"]
                    if not error and isinstance(data, dict):
                        errors = [str(row["error"]) for row in data.get("items", []) if row.get("error")]
                        error = "; ".join(errors)[:2048] or None
                    if error != self.errors.get(metric):
                        self.agent.audit("monitoring_error" if error else "monitoring_recovered", metric=metric, error=error)
                        self.errors[metric] = error
                    if metric in ("cpu", "memory") and isinstance(data, dict):
                        trend[metric] = data["percent"]
                self.history.append(trend)
            try:
                await asyncio.wait_for(self.wake.wait(), max(0.1, config.interval_seconds - (time.monotonic() - started)))
            except TimeoutError:
                pass

    async def close(self) -> None:
        self.stopping = True
        self.wake.set()
        if self.task:
            await self.task
