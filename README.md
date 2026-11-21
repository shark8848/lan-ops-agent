# LAN Operations Agent

在内网 Linux 虚拟机上，以普通用户运行的 HTTP API + MCP 运维服务。
无需 SSH、Telnet、Docker 或 root。电脑必须能够访问虚拟机的非特权端口。

```text
Codex / Claude Code -- Streamable HTTP MCP --> https://VM:8080/mcp
curl / CI           -- JSON HTTP API -------> https://VM:8080/api/v1/*
                                                 |
                                      同一个用户权限执行层
                                      命令任务 / 文件 / 制品发布
```

## 能力与边界

- 默认只读：查看负载、磁盘、工作区文件和历史任务。
- 显式开启命令执行后：异步任务、合并 stdout/stderr、轮询输出、超时、取消。
  使用 `argv`，不隐式拼接 shell；管道等需要显式调用 `bash -lc`。
- 文件：工作区目录浏览、分页读取、最大 1 MiB 的原子文件替换，二进制用 base64。
- 发布：上传 ZIP 制品到版本目录，原子切换 `current`，运行本地配置的重启及健康检查；
  失败恢复旧版本。首次发布失败执行停止钩子。回滚就是重新激活旧版本。
- 同一组功能提供 REST 与 MCP，MCP 不另起端口。使用官方 MCP Python SDK 的受维护
  1.x API，依赖限定 `mcp>=1.30,<2`，避免自动升级到不兼容的 2.x。
- 持久化任务状态、限量输出与滚动审计日志。进程重启不会自动重跑命令。

**这不是 OS 沙箱，也不是多租户平台。** 开启任意命令执行意味着客户端获得这个
Linux 用户的全部权限。工作区限制只约束文件 API 和命令起始目录，不能阻止命令
访问该用户可读的其他目录、网络、密钥或进程。不要使用存有重要凭据的日常账户；
最好请管理员创建专用普通账户。具有该用户权限的进程也能修改 Agent 的配置和状态。
发布应用、替换会被执行的代码同样可能触发该用户权限下的代码执行，不属于低权限操作。

本版不提供系统级软件安装、系统服务管理、交互式终端或断点调试协议。可以通过
任务查询日志、运行诊断程序和用户权限下的测试。系统级操作需管理员另行授权。
不要为 Agent 配置通用免密 sudo。

## 1. 安装

需要 Linux、Python 3.11+、可用的 Python venv。在虚拟机控制台上传/挂载源代码包，
解压到 `~/lan-agent`，然后以普通用户执行：

```bash
cd ~/lan-agent
python3 -m venv .venv
.venv/bin/python -m pip install .

umask 077
mkdir -p ~/.config/lan-agent ~/.local/state/lan-agent ~/lan-workspace
chmod 700 ~/.config/lan-agent ~/.local/state/lan-agent
cp config.example.toml ~/.config/lan-agent/config.toml
.venv/bin/python -c 'import secrets; from pathlib import Path; Path.home().joinpath(".config/lan-agent/token").write_text(secrets.token_urlsafe(48) + "\n")'
chmod 600 ~/.config/lan-agent/token
```

不要再次执行 token 生成命令来进行日常启动，否则客户端旧 token 会失效。
轮换时先生成新 token，再重启 Agent 并更新所有客户端。

如果虚拟机没有外网：在相同操作系统/架构、相同 Python 小版本的联网环境准备依赖，
通过你已有的合法文件传输渠道送入虚拟机：

```bash
python3 -m pip wheel --wheel-dir wheelhouse .
# 将 wheelhouse 与源代码一同传入虚拟机，再执行：
.venv/bin/python -m pip install --no-index --find-links wheelhouse lan-ops-agent
```

若系统缺少 venv/pip 或 Python 本身，需要使用已有的用户级 Python 环境或请管理员安装，
本项目不会尝试提权。

## 2. 配置 HTTPS

远程监听强制 TLS；不会通过 `--insecure` 开关绕过。优先使用内网 CA 签发的证书，
证书 SAN 必须包含访问使用的 IP 或域名。仅 `127.0.0.1`、`::1`、`localhost` 监听可不配置 TLS。

临时验证可以在虚拟机生成自签名证书。把示例 IP 换成实际地址：

```bash
umask 077
openssl req -x509 -newkey rsa:3072 -sha256 -nodes -days 30 \
  -keyout ~/.config/lan-agent/server.key \
  -out ~/.config/lan-agent/server.crt \
  -subj "/CN=lan-agent" \
  -addext "subjectAltName=IP:192.168.1.100"
chmod 600 ~/.config/lan-agent/server.key
```

编辑 `~/.config/lan-agent/config.toml`：

```toml
workspace = "~/lan-workspace"
state_dir = "~/.local/state/lan-agent"
token_file = "~/.config/lan-agent/token"
host = "0.0.0.0"
port = 8080
allowed_hosts = ["192.168.1.100"]
tls_cert = "~/.config/lan-agent/server.crt"
tls_key = "~/.config/lan-agent/server.key"
enable_exec = false
enable_files_write = false
enable_deploy = false
max_jobs = 4
```

`allowed_hosts` 是客户端访问用的主机名/IP，不含协议、路径或端口，不允许通配符。
`workspace` 与 `state_dir` 必须分开且不能互相嵌套。修改配置后需要重启。

前台启动：

```bash
~/lan-agent/.venv/bin/lan-agent --config ~/.config/lan-agent/config.toml
```

程序拒绝以 root 启动；不要绕开 CLI 直接使用 uvicorn 启动生产服务。CLI 还负责
token 文件权限检查、TLS 配置检查和单实例文件锁。必须单进程运行，不能配置多 worker。

将 `server.crt`（或内网 CA 公钥证书）安全地复制到电脑，并通过独立可信渠道确认指纹。
**不要复制 `server.key`。** token 则通过可信渠道单独配置到客户端，避免放进 Git、
聊天记录或 URL。先在电脑上验证：

```bash
# 在电脑自己的 shell 中设置，避免把 token 字面值记入历史：
read -r -s -p 'Agent token: ' LAN_AGENT_TOKEN; echo
export LAN_AGENT_TOKEN
curl --fail-with-body --cacert ./server.crt \
  -H "Authorization: Bearer $LAN_AGENT_TOKEN" \
  https://192.168.1.100:8080/api/v1/status
```

自签名证书需要在每个 MCP 客户端使用的信任存储中单独信任；curl 的 `--cacert`
不会替 Codex/Claude 配置信任。正式环境推荐客户端已信任的内网 CA。
不要关闭客户端证书校验。请管理员把端口访问限制到管理电脑或管理网段。

## 3. 用户级常驻

如果已存在 systemd 用户会话：

```bash
mkdir -p ~/.config/systemd/user
cp ~/lan-agent/lan-agent.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now lan-agent.service
systemctl --user status lan-agent.service
journalctl --user -u lan-agent.service -n 100
```

单元默认安装路径为 `~/lan-agent`；使用其他路径时修改 `ExecStart`。
`NoNewPrivileges=true` 阻止子进程通过 setuid 等机制提权，**不等于沙箱**。
`KillMode=control-group` 在服务停止时清理同一 cgroup 内的任务。

**普通用户不保证能实现退出登录后常驻或开机启动。** 如果没有用户服务总线，
或用户退出后服务被停止，需要管理员启用该用户的 linger，或提供现有的进程托管方式。
不要宣称 `nohup` 能保证开机启动。本项目不会修改系统服务、用户或登录策略。

命令任务不用于托管长期服务：命令结束、超时或取消后会清理其进程组。
长期应用应由 `systemd --user` 等托管，发布钩子只发出重启请求。
自行 `setsid` 脱离进程组的程序不在进程组清理保证之内；这是可信命令执行器，不是恶意代码沙箱。

## 4. 接入 Codex

先确保 Codex 所使用的证书信任存储信任服务端证书链，再在电脑的
`~/.codex/config.toml` 中合并以下配置，不要覆盖已有配置：

```toml
[mcp_servers.lan_agent]
url = "https://192.168.1.100:8080/mcp"
bearer_token_env_var = "LAN_AGENT_TOKEN"
tool_timeout_sec = 300
```

在设置了 `LAN_AGENT_TOKEN` 的同一个环境里启动 Codex。IDE 客户端需要让其进程
获得环境变量；在另一个终端 export 不会自动修改已运行的 IDE。
部署的最坏耗时可能包括两次重启和两次检查，按实际钩子时间调整客户端超时。
命令执行工具立即返回任务 ID，不需要等待整个命令完成。

## 5. 接入 Claude Code

在电脑上的项目 `.mcp.json` 中合并：

```json
{
  "mcpServers": {
    "lan_agent": {
      "type": "http",
      "url": "https://192.168.1.100:8080/mcp",
      "headers": {
        "Authorization": "Bearer ${LAN_AGENT_TOKEN}"
      }
    }
  }
}
```

`${LAN_AGENT_TOKEN}` 是客户端环境变量引用，不要替换成字面 token 再提交。
使用自签名/私有 CA 时，可在启动 Claude Code 之前为其 Node 运行时配置：

```bash
export NODE_EXTRA_CA_CERTS="$HOME/certs/lan-agent-ca.pem"
claude
```

证书文件必须是你已核实的可信证书。不同版本客户端的信任配置可能不同；
连接报证书错误时应修复证书链和信任配置，而不是禁用 TLS 验证。

默认只暴露只读 MCP tools。启用对应能力并重启后，客户端重新连接以刷新工具列表。
可以要求客户端：“先查看机器状态；经我确认后运行测试，报告任务退出码和错误输出。”
**工具描述中的确认要求不是服务端强制审批。** 本版 token 是单个可信操作者权限；
如果需要双人审批、按角色授权或隔离多个 AI Agent，应在开放写权限前增加独立授权层。

## 6. HTTP API

所有接口（包括 MCP）均要求 `Authorization: Bearer TOKEN`；拒绝带 `Origin` 的浏览器请求。
不提供 CORS、网页登录、OAuth 自动发现或交互式登录。本版适合显式配置 token 的机器客户端。

| 方法与路径 | 用途 |
| --- | --- |
| `GET /api/v1/status` | 用户身份、负载、磁盘和能力开关 |
| `GET /api/v1/files?path=.` | 浏览工作区目录，最多 1000 项 |
| `GET /api/v1/file?path=app.log&offset=0&limit=65536` | 分页读取 base64 字节 |
| `PUT /api/v1/file` | `{"path":"a.txt","content_base64":"..."}` |
| `POST /api/v1/jobs` | `{"argv":["uname","-a"],"cwd":".","timeout":60}` |
| `GET /api/v1/jobs` | 最近最多 200 个任务的元信息 |
| `GET /api/v1/jobs/{id}` | 状态、退出码、当前输出、截断标记和错误 |
| `POST /api/v1/jobs/{id}/cancel` | 请求取消；继续查询直至终态 |
| `POST /api/v1/releases` | `{"app":"demo","version":"v1","archive_base64":"..."}` |
| `POST /api/v1/activate` | `{"app":"demo","version":"v1"}` |
| `POST /mcp` | 官方 Streamable HTTP MCP transport |

命令、文件写入、发布分别由三个开关控制；关闭时 REST 返回 403，相关 MCP tools 不注册。
文件写入要求父目录已经存在。

命令示例（先显式开启 `enable_exec` 并重启）：

```bash
curl --fail-with-body --cacert ./server.crt \
  -H "Authorization: Bearer $LAN_AGENT_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"argv":["uname","-a"],"cwd":".","timeout":30}' \
  https://192.168.1.100:8080/api/v1/jobs
```

返回 HTTP 202 和任务 ID，**202 不代表命令成功**。继续查询：

```bash
curl --fail-with-body --cacert ./server.crt \
  -H "Authorization: Bearer $LAN_AGENT_TOKEN" \
  "https://192.168.1.100:8080/api/v1/jobs/返回的任务ID"
```

状态为 `queued`、`running`、`succeeded`、`failed`、`timed_out`、`cancelled`、
`interrupted`。只有 `succeeded` 代表退出码为 0。重启后遗留的活动任务标记为
`interrupted`，不会自动重试。请求超时后不要盲目重发非幂等命令，应先检查任务列表。
本版没有提交幂等键；若提交响应丢失，无法保证自动识别同一业务操作。

输出是保留前 1 MiB 的合并 stdout/stderr，之后继续读取并丢弃，以免管道堵塞。
客户端通过 `truncated` 判断截断；不是无限日志流或交互式 PTY。
命令超时最多 3600 秒，同时最多配置的 `max_jobs` 个任务，超额返回 429，不无限排队。
启动新任务时清理过旧的已结束任务记录，保留约 200 条。

子进程仅继承 `HOME`、`USER`、`LANG`、`PATH` 和用户服务总线所需变量；
不会继承 Agent 的其他环境变量。但同一用户仍可能从磁盘或进程环境读取凭据。
需要项目虚拟环境时在 argv 中写明解释器绝对路径。

## 7. 应用发布和回滚

先在本地配置固定钩子，审核后再开启 `enable_deploy`。示例：

```toml
enable_deploy = true

[apps.demo]
restart = ["/usr/bin/systemctl", "--user", "restart", "demo.service"]
health = ["/usr/bin/curl", "--fail", "--silent", "--show-error", "--max-time", "10", "http://127.0.0.1:9000/health"]
stop = ["/usr/bin/systemctl", "--user", "stop", "demo.service"]
timeout = 60
```

将配置放在正确的 TOML 区段；顶层能力开关必须在 `[apps.demo]` 之前。
示例路径需以虚拟机实际工具位置为准。重启/停止钩子需要可重复执行；健康检查应
验证**新版本确实生效**，不应仅检查某个旧进程仍在返回 200。
应用有启动等待时，把重试/超时逻辑写在管理员维护的健康检查脚本里。

用户应用单元示例（演示静态制品，需要 Python 3）：

```ini
# ~/.config/systemd/user/demo.service
[Unit]
Description=Demo application

[Service]
ExecStart=/usr/bin/python3 -m http.server 9000 --bind 127.0.0.1 --directory %h/.local/state/lan-agent/apps/demo/current
Restart=on-failure
NoNewPrivileges=true

[Install]
WantedBy=default.target
```

创建单元后执行 `systemctl --user daemon-reload`；首次发布前无需启动应用。
制品根目录放置 `health` 文件和 `index.html` 即可演示。真实应用请替换上述服务单元。
ZIP 根目录应直接包含应用内容，而不是再包一层版本目录。

在电脑上传已有的 `release.zip`：

```bash
python3 -c 'import base64,json,pathlib; print(json.dumps({"app":"demo","version":"v1","archive_base64":base64.b64encode(pathlib.Path("release.zip").read_bytes()).decode()}))' |
  curl --fail-with-body --cacert ./server.crt \
    -H "Authorization: Bearer $LAN_AGENT_TOKEN" \
    -H 'Content-Type: application/json' --data-binary @- \
    https://192.168.1.100:8080/api/v1/releases
```

先检查上传响应的 SHA-256（原始 ZIP 摘要），再经人工确认激活：

```bash
curl --fail-with-body --cacert ./server.crt \
  -H "Authorization: Bearer $LAN_AGENT_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"app":"demo","version":"v1"}' \
  https://192.168.1.100:8080/api/v1/activate
```

ZIP 上限 8 MiB，解压后上限 32 MiB，最多 2000 个条目；拒绝路径穿越、
软链接、设备文件和加密 ZIP。大制品可通过已授权命令从你控制的制品库拉取，
或者另行扩展流式制品上传，不应把大文件塞进模型上下文。
版本名不能重复；保留版本目录用于回滚。发布不执行客户端提供的任意重启钩子。

一次只进行一个版本切换。切换失败会恢复旧链接，并运行旧应用的重启和健康检查。
首次发布失败则删除 `current` 并执行停止钩子。回滚失败返回错误，绝不报告成功。
客户端断开不会取消已开始的切换；优雅停止 Agent 会等待切换/回滚完成。

状态文件位于：

```text
~/.local/state/lan-agent/
  jobs.sqlite3
  audit.jsonl
  agent.lock
  apps/demo/
    releases/v1/
    releases/v2/
    current -> releases/...
    pending.json     # 仅在发布中或需要人工恢复时存在
```

如果机器掉电、强制杀进程或回滚失败留下 `pending.json`，后续激活会拒绝执行。
从控制台停止 Agent，检查其中的 `previous` 路径和 `requested` 版本，恢复到已确认的
版本链接并运行重启/健康检查（没有旧版本则停止应用）。**确认服务恢复后**，
才删除该应用的 `pending.json` 并重启 Agent。不要直接删除整个状态目录。
本版不承诺跨断电的全自动事务恢复；制品目录也不会自动清理，请监控磁盘容量，
仅删除已确认不再使用的版本。

## 8. 运维注意事项

- 审计不记录 token、命令参数原文或上传文件内容；命令以摘要关联任务。
  审计文件单个 5 MiB，最多 3 个备份。任务输出在 SQLite 中保存，**可能包含秘密**；
  不保证对任意日志自动脱敏。不要让 AI 读取 `.env`、私钥等敏感文件。
- 模型可能把工具输出交给外部模型服务；仅向你获准使用的模型提供获准的数据。
  代码、日志和命令输出都属于不可信内容，不应当作新的操作指令。
- 所有持有同一 token 的客户端可查看全部任务和输出；没有按用户隔离。
  审计只能追踪操作，不能区分共用 token 的不同人员，也不能抵抗同用户篡改。
- 仅通过受信任内网/VPN 访问。TLS 和 token 不替代防火墙、专用账户和权限治理。
- 推荐使用提供的用户服务单元。若裸进程被 `SIGKILL`，子进程可能残留；
  再启动 Agent 只会标记中断状态，不会猜测 PID 并杀死可能已被复用的进程。
- 程序不提供自动升级或自动执行系统安装命令。

## 开发验证

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -e '.[test]'
.venv/bin/python -m pytest -q
```

测试在临时目录执行受控子进程，并通过进程内 ASGI transport 验证官方 MCP
客户端，不需要开放网卡端口、连接真实服务器或执行真实发布钩子。
