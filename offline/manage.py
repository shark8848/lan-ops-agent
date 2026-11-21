from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import fcntl
import hashlib
import http.client
import ipaddress
import json
import os
from pathlib import Path
import platform
import re
import secrets
import select
import shutil
import signal
import socket
import ssl
import subprocess
import sys
import time
import tomllib

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

from lan_agent.core import Settings


ROOT = Path(__file__).resolve().parent


class ControlError(Exception):
    pass


def private_write(path: Path, content: bytes) -> None:
    with path.open("xb") as handle:
        handle.write(content)
        handle.flush()
        os.fsync(handle.fileno())
    path.chmod(0o600)


def verify_bundle(root: Path) -> None:
    manifest = json.loads((root / "bundle-manifest.json").read_text())
    for name, expected in manifest.items():
        path = root / name
        if path.is_symlink():
            if expected.get("link") != os.readlink(path):
                raise ControlError(f"Integrity check failed: {name}")
        elif "sha256" not in expected or not path.is_file():
            raise ControlError(f"Missing or changed bundle file: {name}")
        else:
            with path.open("rb") as handle:
                digest = hashlib.file_digest(handle, "sha256").hexdigest()
            if digest != expected["sha256"]:
                raise ControlError(f"Integrity check failed: {name}")


def validate_server_name(value: str) -> x509.GeneralName:
    try:
        return x509.IPAddress(ipaddress.ip_address(value))
    except ValueError:
        if len(value) > 253 or not all(
            re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", label)
            for label in value.split(".")
        ):
            raise ControlError("server-name must be an IP address or DNS hostname")
        return x509.DNSName(value)


def configure(args: argparse.Namespace, config: Path) -> None:
    directory = config.parent
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    if directory.stat().st_uid != os.getuid() or directory.stat().st_mode & 0o077:
        raise ControlError("Configuration directory must be owned by you and have mode 0700")
    token = directory / "token"
    admin = directory / "admin-token"
    cert = directory / "server.crt"
    key = directory / "server.key"
    if any(path.exists() for path in (token, admin, cert, key, config)):
        raise ControlError("Configuration files already exist; refusing to overwrite credentials")
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=3072)
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "LAN Operations Agent")])
    now = datetime.now(timezone.utc)
    certificate = (
        x509.CertificateBuilder().subject_name(subject).issuer_name(subject)
        .public_key(private_key.public_key()).serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5)).not_valid_after(now + timedelta(days=365))
        .add_extension(x509.SubjectAlternativeName([validate_server_name(args.server_name)]), critical=False)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .sign(private_key, hashes.SHA256())
    )
    private_write(key, private_key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    ))
    private_write(cert, certificate.public_bytes(serialization.Encoding.PEM))
    for path in (token, admin):
        private_write(path, (secrets.token_urlsafe(48) + "\n").encode())
    settings = {
        "workspace": str(Path.home() / "lan-workspace"),
        "state_dir": str(Path.home() / ".local/state/lan-agent"),
        "token_file": str(token), "admin_token_file": str(admin),
        "bootstrap_allowed_cidrs": [], "host": args.bind, "port": args.port,
        "allowed_hosts": [args.server_name], "tls_cert": str(cert), "tls_key": str(key),
        "enable_exec": False, "enable_files_write": False, "enable_deploy": False, "max_jobs": 4,
    }
    Settings.model_validate(settings)
    lines = [f"{name} = {json.dumps(value, ensure_ascii=True)}" for name, value in settings.items()]
    private_write(config, ("\n".join(lines) + "\n").encode())


def install(args: argparse.Namespace) -> int:
    if platform.machine() != "x86_64" or sys.platform != "linux":
        raise ControlError("This package requires Linux x86_64")
    libc, version = platform.libc_ver()
    if libc != "glibc" or tuple(map(int, version.split(".")[:2])) < (2, 35):
        raise ControlError("This package requires glibc >= 2.35 (Ubuntu 22.04 or compatible)")
    prefix = args.prefix.expanduser().resolve()
    config = args.config.expanduser().resolve()
    if prefix.exists():
        raise ControlError(f"Installation path already exists: {prefix}; choose a new --prefix")
    if ROOT == prefix or ROOT in prefix.parents or prefix in ROOT.parents:
        raise ControlError("Install to a directory separate from the extracted bundle")
    if args.reuse_config:
        if not config.is_file():
            raise ControlError("--reuse-config requires an existing config file")
        Settings.model_validate(tomllib.loads(config.read_text()))
    else:
        if not args.server_name:
            raise ControlError("--server-name is required for a new installation")
        validate_server_name(args.server_name)
        ipaddress.ip_address(args.bind)
        if not 1024 <= args.port <= 65535:
            raise ControlError("Port must be between 1024 and 65535")
        if any((config.parent / name).exists() for name in (
            config.name, "token", "admin-token", "server.crt", "server.key"
        )):
            raise ControlError("Existing credentials/configuration found; use --reuse-config to preserve them")
    print("Verifying offline package integrity...", flush=True)
    verify_bundle(ROOT)
    prefix.mkdir(parents=True, mode=0o700)
    private_write(prefix / "INSTALL_INCOMPLETE", b"Do not start this installation until installation completes.\n")
    shutil.copytree(ROOT / "python", prefix / "python", symlinks=True)
    shutil.copytree(ROOT / "licenses", prefix / "licenses", symlinks=True)
    for name in ("manage.py", "start.sh", "stop.sh", "status.sh", "OFFLINE_README.md", "requirements.lock", "BUILD_INFO.json"):
        shutil.copy2(ROOT / name, prefix / name)
    for name in ("start.sh", "stop.sh", "status.sh"):
        (prefix / name).chmod(0o700)
    python = prefix / "python/bin/python3"
    subprocess.run([str(python), "-I", "-m", "pip", "--disable-pip-version-check", "check"], check=True)
    if not args.reuse_config:
        configure(args, config)
    private_write(prefix / "installation.json", json.dumps({"config": str(config)}).encode())
    (prefix / "INSTALL_INCOMPLETE").unlink()
    print(f"Installed without network access: {prefix}")
    print(f"Configuration: {config}")
    print(f"Start:  {prefix / 'start.sh'}")
    print(f"Stop:   {prefix / 'stop.sh'}")
    print(f"Status: {prefix / 'status.sh'}")
    print("No service was started. Tokens are stored locally, never included in this package.")
    return 0


def configuration() -> tuple[Path, Settings]:
    if (ROOT / "INSTALL_INCOMPLETE").exists():
        raise ControlError("Installation is incomplete; do not start it")
    metadata = ROOT / "installation.json"
    if not metadata.is_file():
        raise ControlError("Run install.sh first; then use commands from the installed directory")
    config = Path(json.loads(metadata.read_text())["config"]).resolve()
    return config, Settings.model_validate(tomllib.loads(config.read_text()))


def proc_identity(pid: int) -> tuple[str, list[str]] | None:
    directory = Path(f"/proc/{pid}")
    try:
        if directory.stat().st_uid != os.getuid():
            return None
        fields = (directory / "stat").read_text().rpartition(")")[2].split()
        if fields[0] in ("Z", "X"):
            return None
        command = (directory / "cmdline").read_bytes().rstrip(b"\0").split(b"\0")
        return fields[19], [part.decode() for part in command]
    except (FileNotFoundError, ProcessLookupError, PermissionError):
        return None


def expected_command(config: Path) -> list[str]:
    return [str(ROOT / "python/bin/python3"), "-I", "-m", "lan_agent.server", "--config", str(config)]


def matches(record: dict, config: Path) -> bool:
    pid = record.get("pid")
    if not isinstance(pid, int) or pid <= 1:
        return False
    identity = proc_identity(pid)
    return identity is not None and identity == (record.get("start_time"), expected_command(config))


def load_record(path: Path) -> dict | None:
    if not path.exists():
        return None
    value = json.loads(path.read_text())
    if not isinstance(value, dict):
        raise ControlError("Invalid PID metadata; refusing to signal any process")
    return value


def probe(settings: Settings, expected_pid: int) -> None:
    host = settings.allowed_hosts[0]
    target = {"0.0.0.0": "127.0.0.1", "::": "::1"}.get(settings.host, settings.host)
    admin = settings.admin_token_file.expanduser().read_text().strip()
    host_header = f"[{host}]" if ":" in host else host
    raw = socket.create_connection((target, settings.port), timeout=2)
    if settings.tls_cert:
        context = ssl.create_default_context(cafile=str(settings.tls_cert.expanduser()))
        try:
            connection = context.wrap_socket(raw, server_hostname=host)
        except (OSError, ValueError):
            raw.close()
            raise
    else:
        connection = raw
    with connection:
        connection.sendall((
            f"GET /api/admin/status HTTP/1.1\r\nHost: {host_header}:{settings.port}\r\n"
            f"Authorization: Bearer {admin}\r\nConnection: close\r\n\r\n"
        ).encode("ascii"))
        response = http.client.HTTPResponse(connection)
        response.begin()
        body = response.read(65536)
        if response.status != 200:
            raise ControlError(f"Health check returned HTTP {response.status}")
        status = json.loads(body)
        if (
            status.get("pid") != expected_pid or status.get("uid") != os.getuid()
            or status.get("workspace") != str(settings.workspace.expanduser().resolve())
        ):
            raise ControlError("Health check returned an unexpected agent identity")


def wait_stopped(pidfd: int, timeout: int) -> bool:
    poll = select.poll()
    poll.register(pidfd, select.POLLIN)
    return bool(poll.poll(timeout * 1000))


def signal_owned(record: dict, config: Path, timeout: int) -> bool:
    try:
        pidfd = os.pidfd_open(record["pid"])
    except ProcessLookupError:
        return True
    try:
        # Recheck identity after obtaining a stable process handle to prevent PID reuse races.
        if not matches(record, config):
            raise ControlError("PID identity changed; no signal was sent")
        try:
            signal.pidfd_send_signal(pidfd, signal.SIGTERM)
        except ProcessLookupError:
            return True
        return wait_stopped(pidfd, timeout)
    finally:
        os.close(pidfd)


def lifecycle(args: argparse.Namespace) -> int:
    config, settings = configuration()
    run = ROOT / "run"
    run.mkdir(exist_ok=True, mode=0o700)
    record_file = run / "agent.json"
    log_dir = ROOT / "logs"
    log_dir.mkdir(exist_ok=True, mode=0o700)
    with (run / "control.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        record = load_record(record_file)
        live = record is not None and matches(record, config)
        if args.command == "stop":
            if not live:
                record_file.unlink(missing_ok=True)
                print("Agent is stopped; no signal sent.")
                return 0
            assert record is not None
            if not signal_owned(record, config, args.timeout):
                raise ControlError(
                    f"Shutdown still in progress (PID {record['pid']}); no force kill was sent. "
                    "Use stop.sh --timeout 1300 to wait for deployment rollback."
                )
            record_file.unlink(missing_ok=True)
            print("Agent stopped.")
            return 0
        if args.command == "status":
            if not live:
                print("Agent is not running (no matching owned process).")
                return 3
            probe(settings, record["pid"])
            print(f"Agent is running and healthy (PID {record['pid']}).")
            return 0
        if live:
            probe(settings, record["pid"])
            print(f"Agent is already running and healthy (PID {record['pid']}).")
            return 0
        with (log_dir / "agent.log").open("ab", buffering=0) as output:
            process = subprocess.Popen(
                expected_command(config), stdin=subprocess.DEVNULL, stdout=output,
                stderr=subprocess.STDOUT, start_new_session=True, close_fds=True,
            )
        identity = proc_identity(process.pid)
        if identity is None:
            raise ControlError(f"Agent exited at startup; inspect {log_dir / 'agent.log'}")
        record = {"pid": process.pid, "start_time": identity[0]}
        temporary = run / f".agent-{secrets.token_hex(8)}.json"
        private_write(temporary, json.dumps(record).encode())
        os.replace(temporary, record_file)
        deadline = time.monotonic() + args.timeout
        reason = "No response yet"
        while time.monotonic() < deadline:
            if process.poll() is not None:
                record_file.unlink(missing_ok=True)
                raise ControlError(f"Agent exited with code {process.returncode}; inspect {log_dir / 'agent.log'}")
            try:
                probe(settings, process.pid)
                if process.poll() is not None:
                    continue
                hostname = settings.allowed_hosts[0]
                scheme = "https" if settings.tls_cert else "http"
                print(f"Agent started and healthy (PID {process.pid}).")
                print(f"Portal: {scheme}://{hostname}:{settings.port}/portal/")
                print(f"Log: {log_dir / 'agent.log'}")
                return 0
            except (OSError, http.client.HTTPException, ControlError, ValueError) as exc:
                reason = str(exc)
                time.sleep(0.25)
        if matches(record, config) and signal_owned(record, config, 5):
            record_file.unlink(missing_ok=True)
        raise ControlError(f"Startup health check failed: {reason}; inspect {log_dir / 'agent.log'}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Offline LAN Agent installation and lifecycle commands")
    commands = parser.add_subparsers(dest="command", required=True)
    install_parser = commands.add_parser("install")
    install_parser.add_argument("--prefix", type=Path, default=Path.home() / "lan-ops-agent")
    install_parser.add_argument("--config", type=Path, default=Path.home() / ".config/lan-agent/config.toml")
    install_parser.add_argument("--server-name", help="IP/DNS name used to access this VM")
    install_parser.add_argument("--bind", default="0.0.0.0")
    install_parser.add_argument("--port", type=int, default=8080)
    install_parser.add_argument("--reuse-config", action="store_true")
    commands.add_parser("start").add_argument("--timeout", type=int, default=30)
    commands.add_parser("stop").add_argument("--timeout", type=int, default=60)
    commands.add_parser("status")
    args = parser.parse_args()
    os.umask(0o077)
    if os.geteuid() == 0:
        parser.error("Run as an ordinary user, not root")
    if hasattr(args, "timeout") and not 1 <= args.timeout <= 1300:
        parser.error("--timeout must be between 1 and 1300 seconds")
    try:
        return install(args) if args.command == "install" else lifecycle(args)
    except (ControlError, OSError, ValueError, subprocess.CalledProcessError, http.client.HTTPException) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
