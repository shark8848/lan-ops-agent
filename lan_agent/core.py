from __future__ import annotations

import asyncio
import base64
import binascii
from contextvars import ContextVar
import hashlib
import ipaddress
import io
import json
import logging
import logging.handlers
import os
from pathlib import Path
import re
import shutil
import signal
import sqlite3
import stat
import time
import uuid
import zipfile

from pydantic import BaseModel, ConfigDict, Field, field_validator


audit_context: ContextVar[dict[str, str] | None] = ContextVar("audit_context", default=None)


class AgentError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


class AppProfile(BaseModel):
    model_config = ConfigDict(extra="forbid")
    restart: list[str] = Field(min_length=1)
    health: list[str] = Field(min_length=1)
    stop: list[str] = Field(min_length=1)
    timeout: int = Field(default=60, ge=1, le=300)


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    workspace: Path
    state_dir: Path
    token_file: Path
    admin_token_file: Path = Path("~/.config/lan-agent/admin-token")
    bootstrap_allowed_cidrs: list[str] = Field(default_factory=list, max_length=64)
    host: str = "127.0.0.1"
    port: int = Field(default=8080, ge=1024, le=65535)
    allowed_hosts: list[str] = Field(default_factory=lambda: ["localhost", "127.0.0.1"])
    tls_cert: Path | None = None
    tls_key: Path | None = None
    enable_exec: bool = False
    enable_files_write: bool = False
    enable_deploy: bool = False
    max_jobs: int = Field(default=4, ge=1, le=16)
    docker_socket: Path = Path("/var/run/docker.sock")
    apps: dict[str, AppProfile] = Field(default_factory=dict)

    @field_validator("bootstrap_allowed_cidrs")
    @classmethod
    def validate_cidrs(cls, values: list[str]) -> list[str]:
        return list(dict.fromkeys(str(ipaddress.ip_network(value, strict=False)) for value in values))


class Command(BaseModel):
    model_config = ConfigDict(extra="forbid")
    argv: list[str] = Field(min_length=1, max_length=128)
    cwd: str = "."
    timeout: int = Field(default=60, ge=1, le=3600)


NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}\Z")
OUTPUT_LIMIT = 1024 * 1024
FILE_LIMIT = 1024 * 1024
ARCHIVE_LIMIT = 8 * 1024 * 1024
EXPANDED_LIMIT = 32 * 1024 * 1024


def check_name(value: str) -> str:
    if not NAME.fullmatch(value):
        raise AgentError("Name must be 1-64 ASCII letters, digits, dots, underscores or hyphens")
    return value


class Agent:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.root = settings.workspace.expanduser().resolve()
        self.state = settings.state_dir.expanduser().resolve()
        if self.root == self.state or self.root in self.state.parents or self.state in self.root.parents:
            raise AgentError("workspace and state_dir must be separate, non-nested directories")
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.state.mkdir(parents=True, exist_ok=True, mode=0o700)
        if self.state.stat().st_uid != os.getuid() or self.state.stat().st_mode & 0o077:
            raise AgentError("state_dir must be owned by the current user with mode 0700")
        self.log = logging.getLogger(f"lan-agent.audit.{uuid.uuid4().hex}")
        self.log.setLevel(logging.INFO)
        self.log.propagate = False
        self.handler = logging.handlers.RotatingFileHandler(
            self.state / "audit.jsonl", maxBytes=5 * 1024 * 1024, backupCount=3
        )
        self.log.addHandler(self.handler)
        self._db: sqlite3.Connection | None = None
        self.workers: dict[str, asyncio.Task[None]] = {}
        self.cancellations: dict[str, asyncio.Event] = {}
        self.deploy_lock = asyncio.Lock()
        self.active_deployments: set[asyncio.Task[dict[str, object]]] = set()
        self.closing = False

    @property
    def db(self) -> sqlite3.Connection:
        if self._db is None:
            self.open_database()
        assert self._db is not None
        return self._db

    def open_database(self) -> None:
        if self._db is not None:
            return
        db = sqlite3.connect(self.state / "jobs.sqlite3")
        db.row_factory = sqlite3.Row
        db.execute(
            """CREATE TABLE IF NOT EXISTS jobs (
                id TEXT PRIMARY KEY, created REAL, status TEXT,
                exit_code INTEGER, output BLOB, truncated INTEGER, error TEXT
            )"""
        )
        columns = {row["name"] for row in db.execute("PRAGMA table_info(jobs)")}
        for column in ("actor", "peer_ip"):
            if column not in columns:
                db.execute(f"ALTER TABLE jobs ADD COLUMN {column} TEXT")
        db.execute(
            """CREATE TABLE IF NOT EXISTS audit_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT, time REAL NOT NULL,
                event TEXT NOT NULL, actor TEXT, peer_ip TEXT, request_id TEXT, details TEXT NOT NULL
            )"""
        )
        db.execute("CREATE INDEX IF NOT EXISTS audit_event_name ON audit_events(event, id)")
        db.execute(
            "UPDATE jobs SET status='interrupted', error='Agent restarted during execution' "
            "WHERE status IN ('queued', 'running')"
        )
        db.commit()
        self._db = db
        self.audit("startup", exec_enabled=self.settings.enable_exec, deploy_enabled=self.settings.enable_deploy)

    def audit(self, event: str, **fields: object) -> None:
        context = audit_context.get() or {}
        now = time.time()
        if self._db is not None:
            cursor = self._db.execute(
                "INSERT INTO audit_events(time,event,actor,peer_ip,request_id,details) VALUES (?,?,?,?,?,?)",
                (now, event, context.get("actor"), context.get("peer_ip"),
                 context.get("request_id"), json.dumps(fields)),
            )
            self._db.execute("DELETE FROM audit_events WHERE id <= ?", (cursor.lastrowid - 10000,))
            self._db.commit()
        self.log.info(json.dumps({"time": now, "event": event, **context, **fields}))

    def list_audit(
        self, event: str = "", actor: str = "", peer_ip: str = "",
        before: int | None = None, limit: int = 50,
    ) -> dict[str, object]:
        if not 1 <= limit <= 200:
            raise AgentError("Audit page size must be 1-200")
        clauses = []
        values: list[object] = []
        for column, value in (("event", event), ("actor", actor), ("peer_ip", peer_ip)):
            if value:
                clauses.append(f"{column} = ?")
                values.append(value)
        if before is not None:
            clauses.append("id < ?")
            values.append(before)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        rows = self.db.execute(
            "SELECT * FROM audit_events" + where + " ORDER BY id DESC LIMIT ?", (*values, limit + 1)
        ).fetchall()
        items = [{**dict(row), "details": json.loads(row["details"])} for row in rows[:limit]]
        return {"items": items, "next_cursor": items[-1]["id"] if len(rows) > limit else None}

    def workspace_path(self, name: str) -> Path:
        path = (self.root / name).resolve()
        if path != self.root and self.root not in path.parents:
            raise AgentError("Path is outside the workspace", 403)
        return path

    def status(self) -> dict[str, object]:
        disk = shutil.disk_usage(self.root)
        return {
            "pid": os.getpid(),
            "uid": os.getuid(),
            "load_average": list(os.getloadavg()),
            "disk_free_bytes": disk.free,
            "workspace": str(self.root),
            "exec_enabled": self.settings.enable_exec,
            "files_write_enabled": self.settings.enable_files_write,
            "deploy_enabled": self.settings.enable_deploy,
            "active_jobs": len(self.workers),
        }

    def list_files(self, path: str = ".") -> dict[str, object]:
        directory = self.workspace_path(path)
        if not directory.is_dir():
            raise AgentError("Directory does not exist", 404)
        entries = []
        for entry in directory.iterdir():
            if len(entries) >= 1000:
                raise AgentError("Directory exceeds 1000 entries; choose a narrower directory", 413)
            entries.append({"name": entry.name, "symlink": entry.is_symlink(), "directory": entry.is_dir()})
        self.audit("list_files", path=path)
        return {"entries": sorted(entries, key=lambda entry: str(entry["name"]))}

    def read_file(self, path: str, offset: int = 0, limit: int = 65536) -> dict[str, object]:
        if offset < 0 or not 1 <= limit <= FILE_LIMIT:
            raise AgentError("Invalid offset or limit")
        target = self.workspace_path(path)
        if not target.is_file():
            raise AgentError("Regular file does not exist", 404)
        with target.open("rb") as handle:
            handle.seek(offset)
            data = handle.read(limit + 1)
        self.audit("read_file", path=path, offset=offset)
        return {
            "content_base64": base64.b64encode(data[:limit]).decode(),
            "next_offset": offset + len(data[:limit]),
            "has_more": len(data) > limit,
        }

    def write_file(self, path: str, content_base64: str) -> dict[str, object]:
        if not self.settings.enable_files_write:
            raise AgentError("File writes are disabled", 403)
        data = self.decode(content_base64, FILE_LIMIT)
        target = self.workspace_path(path)
        if not target.parent.is_dir() or target == self.root:
            raise AgentError("Parent directory must already exist")
        temporary = target.parent / f".upload-{uuid.uuid4().hex}"
        try:
            with temporary.open("xb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)
        self.audit("write_file", path=path, bytes=len(data), sha256=hashlib.sha256(data).hexdigest())
        return {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}

    @staticmethod
    def decode(value: str, limit: int) -> bytes:
        if len(value) > 4 * ((limit + 2) // 3):
            raise AgentError("Payload is too large", 413)
        try:
            data = base64.b64decode(value, validate=True)
        except (ValueError, binascii.Error) as exc:
            raise AgentError("Invalid base64 payload") from exc
        if len(data) > limit:
            raise AgentError("Payload is too large", 413)
        return data

    async def submit(self, command: Command) -> dict[str, object]:
        if not self.settings.enable_exec:
            raise AgentError("Command execution is disabled", 403)
        if self.closing:
            raise AgentError("Agent is shutting down", 503)
        if len(self.workers) >= self.settings.max_jobs:
            raise AgentError("Concurrent job limit reached", 429)
        cwd = self.workspace_path(command.cwd)
        if not cwd.is_dir():
            raise AgentError("Working directory does not exist", 404)
        if any("\0" in arg for arg in command.argv) or not command.argv[0]:
            raise AgentError("Invalid command arguments")
        if sum(len(arg) for arg in command.argv) > 32768:
            raise AgentError("Command arguments exceed 32768 characters", 413)
        job_id = uuid.uuid4().hex
        self.db.execute(
            "DELETE FROM jobs WHERE id IN (SELECT id FROM jobs "
            "WHERE status NOT IN ('queued','running') ORDER BY created DESC LIMIT -1 OFFSET 199)"
        )
        context = audit_context.get() or {}
        self.db.execute(
            "INSERT INTO jobs(id,created,status,output,truncated,actor,peer_ip) "
            "VALUES (?, ?, 'queued', ?, 0, ?, ?)",
            (job_id, time.time(), b"", context.get("actor"), context.get("peer_ip")),
        )
        self.db.commit()
        event = asyncio.Event()
        self.cancellations[job_id] = event
        self.workers[job_id] = asyncio.create_task(self._worker(job_id, command, cwd, event))
        digest = hashlib.sha256(json.dumps(command.argv).encode()).hexdigest()
        self.audit("job_submitted", job_id=job_id, argv_sha256=digest, cwd=command.cwd)
        return self.get_job(job_id)

    @staticmethod
    def kill_group(pid: int) -> None:
        try:
            os.killpg(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass

    async def execute(
        self,
        argv: list[str],
        cwd: Path,
        timeout: int,
        cancel: asyncio.Event,
        job_id: str | None = None,
    ) -> dict[str, object]:
        if cancel.is_set():
            return {"status": "cancelled", "exit_code": None, "output": "", "truncated": False}
        env = {
            key: os.environ[key]
            for key in ("HOME", "USER", "LANG", "PATH", "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS")
            if key in os.environ
        }
        env.setdefault("PATH", "/usr/local/bin:/usr/bin:/bin")
        process = await asyncio.create_subprocess_exec(
            *argv, cwd=cwd, env=env, stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
            start_new_session=True,
        )
        output = bytearray()
        truncated = False

        async def drain() -> None:
            nonlocal truncated
            assert process.stdout is not None
            while chunk := await process.stdout.read(8192):
                room = OUTPUT_LIMIT - len(output)
                output.extend(chunk[:room])
                truncated = truncated or len(chunk) > room
                if job_id:
                    self.db.execute(
                        "UPDATE jobs SET output=?, truncated=? WHERE id=?",
                        (bytes(output), truncated, job_id),
                    )
                    self.db.commit()

        reader = asyncio.create_task(drain())
        waiter = asyncio.create_task(process.wait())
        cancellation = asyncio.create_task(cancel.wait())
        outcome = "failed"
        try:
            done, _ = await asyncio.wait(
                {waiter, cancellation}, timeout=timeout, return_when=asyncio.FIRST_COMPLETED
            )
            if cancellation in done:
                outcome = "cancelled"
            elif waiter in done:
                outcome = "succeeded" if process.returncode == 0 else "failed"
            else:
                outcome = "timed_out"
        finally:
            self.kill_group(process.pid)
            await waiter
            cancellation.cancel()
            await asyncio.gather(cancellation, return_exceptions=True)
            try:
                await asyncio.wait_for(reader, timeout=2)
            except TimeoutError as exc:
                raise AgentError("Output pipe remained open after process-group termination") from exc
        return {
            "status": outcome, "exit_code": process.returncode,
            "output": output.decode("utf-8", errors="replace"), "truncated": truncated,
        }

    async def _worker(self, job_id: str, command: Command, cwd: Path, event: asyncio.Event) -> None:
        try:
            self.db.execute("UPDATE jobs SET status='running' WHERE id=?", (job_id,))
            self.db.commit()
            result = await self.execute(command.argv, cwd, command.timeout, event, job_id)
            self.db.execute(
                "UPDATE jobs SET status=?, exit_code=?, truncated=? WHERE id=?",
                (result["status"], result["exit_code"], result["truncated"], job_id),
            )
            self.db.commit()
            self.audit("job_finished", job_id=job_id, status=result["status"], exit_code=result["exit_code"])
        except (OSError, ValueError, AgentError) as exc:
            self.db.execute("UPDATE jobs SET status='failed', error=? WHERE id=?", (str(exc), job_id))
            self.db.commit()
            self.audit("job_failed", job_id=job_id, error=str(exc))
        finally:
            self.workers.pop(job_id, None)
            self.cancellations.pop(job_id, None)

    def get_job(self, job_id: str) -> dict[str, object]:
        row = self.db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        if row is None:
            raise AgentError("Job does not exist", 404)
        return {**dict(row), "output": row["output"].decode("utf-8", errors="replace"), "truncated": bool(row["truncated"])}

    def list_jobs(self) -> list[dict[str, object]]:
        return [
            dict(row) for row in self.db.execute(
                "SELECT id, created, status, exit_code, truncated, error, actor, peer_ip "
                "FROM jobs ORDER BY created DESC LIMIT 200"
            )
        ]

    def cancel_job(self, job_id: str) -> dict[str, object]:
        job = self.get_job(job_id)
        event = self.cancellations.get(job_id)
        if event:
            event.set()
            self.audit("job_cancel_requested", job_id=job_id)
        return {**job, "cancel_requested": event is not None}

    def app_dir(self, app: str) -> Path:
        check_name(app)
        if not self.settings.enable_deploy:
            raise AgentError("Deployment is disabled", 403)
        if app not in self.settings.apps:
            raise AgentError("App is not configured", 404)
        directory = self.state / "apps" / app
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        return directory

    def stage_release(self, app: str, version: str, archive_base64: str) -> dict[str, object]:
        check_name(version)
        directory = self.app_dir(app)
        data = self.decode(archive_base64, ARCHIVE_LIMIT)
        releases = directory / "releases"
        releases.mkdir(exist_ok=True)
        destination = releases / version
        if destination.exists():
            raise AgentError("Release already exists; versions are immutable", 409)
        temporary = releases / f".staging-{uuid.uuid4().hex}"
        temporary.mkdir(mode=0o700)
        total = 0
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                entries = archive.infolist()
                if not entries or len(entries) > 2000:
                    raise AgentError("Archive must contain 1-2000 entries")
                seen: set[str] = set()
                for entry in entries:
                    relative = Path(entry.filename)
                    mode = entry.external_attr >> 16
                    if (
                        relative.is_absolute() or ".." in relative.parts
                        or "\\" in entry.filename or not relative.parts
                        or (stat.S_IFMT(mode) not in (0, stat.S_IFREG, stat.S_IFDIR))
                        or str(relative) in seen
                    ):
                        raise AgentError("Archive contains an unsafe or duplicate path")
                    seen.add(str(relative))
                    total += entry.file_size
                    if total > EXPANDED_LIMIT or entry.flag_bits & 1:
                        raise AgentError("Archive is encrypted or exceeds expanded size limit", 413)
                    target = temporary / relative
                    if entry.is_dir():
                        target.mkdir(parents=True, exist_ok=True)
                    else:
                        target.parent.mkdir(parents=True, exist_ok=True)
                        with archive.open(entry) as source, target.open("xb") as sink:
                            written = 0
                            while chunk := source.read(65536):
                                written += len(chunk)
                                if written > entry.file_size:
                                    raise AgentError("Archive entry exceeds declared size", 413)
                                sink.write(chunk)
                        target.chmod(0o700 if mode & 0o111 else 0o600)
            os.rename(temporary, destination)
        except (zipfile.BadZipFile, NotImplementedError, RuntimeError) as exc:
            raise AgentError(f"Invalid ZIP archive: {exc}") from exc
        finally:
            if temporary.exists():
                shutil.rmtree(temporary)
        self.audit("release_staged", app=app, version=version, sha256=hashlib.sha256(data).hexdigest())
        return {"app": app, "version": version, "bytes": total, "sha256": hashlib.sha256(data).hexdigest()}

    @staticmethod
    def switch_link(directory: Path, target: Path | None) -> None:
        current = directory / "current"
        if target is None:
            current.unlink(missing_ok=True)
            return
        temporary = directory / f".current-{uuid.uuid4().hex}"
        try:
            temporary.symlink_to(target)
            os.replace(temporary, current)
        finally:
            temporary.unlink(missing_ok=True)

    async def hook(self, argv: list[str], directory: Path, timeout: int) -> None:
        result = await self.execute(argv, directory, timeout, asyncio.Event())
        if result["status"] != "succeeded":
            raise AgentError(
                f"Deployment hook {result['status']}; exit={result['exit_code']}; "
                "inspect application logs locally", 409
            )

    async def activate_release(self, app: str, version: str) -> dict[str, object]:
        check_name(version)
        directory = self.app_dir(app)
        if self.closing or self.deploy_lock.locked():
            raise AgentError("Deployment is busy or agent is shutting down", 409)
        release = directory / "releases" / version
        if not release.is_dir() or release.is_symlink():
            raise AgentError("Release does not exist", 404)
        task = asyncio.create_task(self._activate(app, version, directory, release))
        self.active_deployments.add(task)
        task.add_done_callback(self.deployment_done)
        # Disconnecting an HTTP/MCP client must not interrupt rollback.
        return await asyncio.shield(task)

    def deployment_done(self, task: asyncio.Task[dict[str, object]]) -> None:
        self.active_deployments.discard(task)
        if not task.cancelled() and (error := task.exception()) is not None:
            self.audit("deployment_error", error=str(error))

    async def _activate(self, app: str, version: str, directory: Path, release: Path) -> dict[str, object]:
        async with self.deploy_lock:
            profile = self.settings.apps[app]
            current = directory / "current"
            previous = current.resolve() if current.is_symlink() else None
            if current.exists() and not current.is_symlink():
                raise AgentError("current must be a symlink", 409)
            journal = directory / "pending.json"
            if journal.exists():
                raise AgentError("Interrupted deployment requires local recovery; see pending.json", 409)
            with journal.open("x") as handle:
                json.dump({"previous": str(previous) if previous else None, "requested": version}, handle)
                handle.flush()
                os.fsync(handle.fileno())
            self.audit("activation_started", app=app, version=version)
            try:
                self.switch_link(directory, release)
                await self.hook(profile.restart, directory, profile.timeout)
                await self.hook(profile.health, directory, profile.timeout)
            except (AgentError, OSError, ValueError) as exc:
                try:
                    self.switch_link(directory, previous)
                    await self.hook(profile.restart if previous else profile.stop, directory, profile.timeout)
                    if previous:
                        await self.hook(profile.health, directory, profile.timeout)
                except (AgentError, OSError, ValueError) as rollback_error:
                    self.audit("rollback_failed", app=app, version=version, error=str(rollback_error))
                    raise AgentError("Deployment and rollback failed; local recovery required", 500) from rollback_error
                journal.unlink()
                self.audit("activation_failed_rolled_back", app=app, version=version, error=str(exc))
                raise AgentError(f"Deployment failed; previous state restored: {exc}", 409) from exc
            journal.unlink()
            self.audit("activation_succeeded", app=app, version=version)
            return {"app": app, "version": version, "previous": previous.name if previous else None}

    async def close(self) -> None:
        self.closing = True
        for event in self.cancellations.values():
            event.set()
        results = await asyncio.gather(
            *self.workers.values(), *self.active_deployments, return_exceptions=True
        )
        for result in results:
            if isinstance(result, BaseException):
                self.audit("shutdown_task_error", error=str(result))
        self.audit("shutdown")
        if self._db is not None:
            self._db.close()
        self.handler.close()
        self.log.removeHandler(self.handler)
