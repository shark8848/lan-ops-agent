#!/bin/sh
set -eu
ARCHIVE="$1"
tar -xzf "$ARCHIVE" -C "$HOME"
BUNDLE="$HOME/$(basename "$ARCHIVE" .tar.gz)"
PREFIX="$HOME/agent install"
"$BUNDLE/install.sh" --prefix "$PREFIX" --server-name 127.0.0.1 --bind 127.0.0.1 --port 18080
if "$PREFIX/status.sh"; then
  echo "Unexpected running process before startup" >&2
  exit 1
else
  test "$?" -eq 3
fi
"$PREFIX/start.sh"
"$PREFIX/start.sh"
"$PREFIX/status.sh"
"$PREFIX/python/bin/python3" -I - <<'PY'
import json
from pathlib import Path
import subprocess

root = Path.home() / "agent install"
metadata = root / "run/agent.json"
original = json.loads(metadata.read_text())
metadata.unlink()
try:
    result = subprocess.run([str(root / "start.sh")], capture_output=True, text=True)
    assert result.returncode != 0, "A different process answering on the port must not satisfy startup"
finally:
    metadata.write_text(json.dumps(original))
subprocess.run([str(root / "status.sh")], check=True)
print("Health-check process ownership verified.")
PY
"$PREFIX/python/bin/python3" -I - <<'PY'
import asyncio
import json
from pathlib import Path
import ssl
import time

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

directory = Path.home() / ".config/lan-agent"
admin = (directory / "admin-token").read_text().strip()
bootstrap = (directory / "token").read_text().strip()
context = ssl.create_default_context(cafile=str(directory / "server.crt"))
url = "https://127.0.0.1:18080"
with httpx.Client(base_url=url, verify=context) as client:
    assert client.get("/portal/").status_code == 200
    assert client.get("/api/admin/status").status_code == 401
    assert client.get("/api/v1/status", headers={"Authorization": f"Bearer {bootstrap}"}).status_code == 403
    response = client.post("/api/admin/tokens", headers={"Authorization": f"Bearer {admin}"}, json={
        "name": "offline-smoke", "allowed_cidrs": ["127.0.0.1"], "permissions": ["read"],
    })
    assert response.status_code == 200
    token = response.json()["token"]
    assert client.get("/api/v1/status", headers={"Authorization": f"Bearer {token}"}).status_code == 200
    desired = {"enabled": ["memory", "docker"], "interval_seconds": 2, "disk_paths": ["/"], "interfaces": []}
    assert client.put("/api/admin/monitoring/config", headers={"Authorization": f"Bearer {admin}"}, json=desired).status_code == 200
    for _ in range(100):
        monitoring = client.get("/api/admin/monitoring", headers={"Authorization": f"Bearer {admin}"}).json()
        if monitoring["sample"]:
            break
        time.sleep(.05)
    assert monitoring["sample"]["memory"]["data"]["total"] > 0
    assert monitoring["sample"]["cpu"]["status"] == "disabled"
    assert monitoring["sample"]["docker"]["status"] == "error"
    assert client.get("/api/admin/monitoring", headers={"Authorization": f"Bearer {token}"}).status_code == 401

async def mcp_check():
    async with httpx.AsyncClient(verify=context, headers={"Authorization": f"Bearer {token}"}) as client:
        async with streamable_http_client(url + "/mcp", http_client=client) as streams:
            async with ClientSession(streams[0], streams[1]) as session:
                await session.initialize()
                result = await session.call_tool("system_status", {})
                assert not result.isError
                assert json.loads(result.content[0].text)["uid"] != 0

asyncio.run(mcp_check())
for name in ("token", "admin-token", "server.key"):
    assert (directory / name).stat().st_mode & 0o777 == 0o600
assert admin not in (Path.home() / "agent install/logs/agent.log").read_text()
print("HTTPS Portal, authenticated API, MCP and credential permissions verified.")
PY
"$PREFIX/stop.sh"
"$PREFIX/stop.sh"
"$PREFIX/python/bin/python3" -I - <<'PY'
import json
from pathlib import Path
import subprocess
import sys

root = Path.home() / "agent install"
other = subprocess.Popen([sys.executable, "-I", "-c", "import time; time.sleep(30)"])
try:
    fields = Path(f"/proc/{other.pid}/stat").read_text().rpartition(")")[2].split()
    (root / "run/agent.json").write_text(json.dumps({"pid": other.pid, "start_time": fields[19]}))
    subprocess.run([str(root / "stop.sh")], check=True)
    assert other.poll() is None, "Stop command must not signal an unrelated process"
finally:
    other.terminate()
    other.wait()
print("Unrelated-process protection verified.")
PY
mv "$PREFIX" "$HOME/agent relocated"
PREFIX="$HOME/agent relocated"
"$PREFIX/python/bin/pip" --version
"$PREFIX/start.sh"
"$PREFIX/status.sh"
"$PREFIX/stop.sh"
"$BUNDLE/install.sh" --prefix "$HOME/agent upgraded" --reuse-config
"$HOME/agent upgraded/start.sh"
"$HOME/agent upgraded/python/bin/python3" -I - <<'PY'
from pathlib import Path
import ssl
import httpx

config = Path.home() / ".config/lan-agent"
context = ssl.create_default_context(cafile=str(config / "server.crt"))
headers = {"Authorization": "Bearer " + (config / "admin-token").read_text().strip()}
with httpx.Client(base_url="https://127.0.0.1:18080", verify=context, headers=headers) as client:
    monitoring = client.get("/api/admin/monitoring").json()
    assert monitoring["config"]["enabled"] == ["memory", "docker"]
    assert monitoring["config"]["interval_seconds"] == 2
    assert any(token["name"] == "offline-smoke" for token in client.get("/api/admin/tokens").json())
print("Upgrade preserved access tokens and monitoring settings.")
PY
"$HOME/agent upgraded/stop.sh"
printf '\nchanged\n' >> "$BUNDLE/OFFLINE_README.md"
if "$BUNDLE/install.sh" --prefix "$HOME/must-not-install" --reuse-config; then
  echo "Tampered bundle unexpectedly installed" >&2
  exit 1
fi
test ! -e "$HOME/must-not-install"
echo "Offline install, relocation, lifecycle and integrity checks passed."
