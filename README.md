# LAN Operations Agent

在内网 Linux 虚拟机上，以普通用户运行的 HTTP API + MCP 运维服务。
无需 SSH、Telnet、Docker 或 root。电脑必须能够访问虚拟机的非特权端口。

```text
Codex / Claude Code -- Streamable HTTP MCP --> https://VM:8080/mcp
curl / CI           -- JSON HTTP API -------> https://VM:8080/api/v1/*
Browser             -- Admin Portal -------> https://VM:8080/portal/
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
- 管理 Portal：Vite + React + TypeScript，同源部署，无需额外生产端口或 Node 常驻进程。
  独立管理员 Token 登录，管理每个接入 Token 的 IP/CIDR、操作权限、过期和撤销，
  监控 Job 输出与状态，查询带操作者和来源 IP 的审计事件。

**这不是 OS 沙箱，也不是多租户平台。** 开启任意命令执行意味着客户端获得这个
Linux 用户的全部权限。工作区限制只约束文件 API 和命令起始目录，不能阻止命令
访问该用户可读的其他目录、网络、密钥或进程。不要使用存有重要凭据的日常账户；
最好请管理员创建专用普通账户。具有该用户权限的进程也能修改 Agent 的配置和状态。
发布应用、替换会被执行的代码同样可能触发该用户权限下的代码执行，不属于低权限操作。
管理员/接入 Token 的区分是协议层授权，不是 OS 隔离：具有命令执行能力的客户端
可能读取同一用户的 `admin-token` 文件。因此写入和执行能力只能授予同等级可信客户端；
若需要阻止执行者获取管理凭据，必须把管理面与执行器拆到不同 OS 身份/隔离环境。

本版不提供系统级软件安装、系统服务管理、交互式终端或断点调试协议。可以通过
任务查询日志、运行诊断程序和用户权限下的测试。系统级操作需管理员另行授权。
不要为 Agent 配置通用免密 sudo。

## 网络隔离服务器：完整离线包

Ubuntu 22.04 / x86_64 / glibc 2.35 可使用发布页的
`lan-ops-agent-0.3.0-ubuntu22.04-x86_64.tar.gz`，同时下载同名 `.sha256` 校验文件。
包内自带 Python 3.12.16、全部应用依赖、构建后的 Portal 和启动/停止命令；
目标服务器不需要安装 Python、venv、Node.js 或访问包仓库。

```bash
sha256sum -c lan-ops-agent-0.3.0-ubuntu22.04-x86_64.tar.gz.sha256
tar -xzf lan-ops-agent-0.3.0-ubuntu22.04-x86_64.tar.gz
cd lan-ops-agent-0.3.0-ubuntu22.04-x86_64
./install.sh --server-name 192.168.1.100 --port 8080
~/lan-ops-agent/start.sh
~/lan-ops-agent/status.sh
~/lan-ops-agent/stop.sh
```

替换示例 IP，使用普通用户执行。首次安装只在目标机生成证书与随机凭据，
不会自动开启命令执行或放行空 IP 白名单。完整说明见
[离线安装与生命周期命令](offline/OFFLINE_README.md)。
后台运行不保证开机启动或退出登录后常驻；需要这些能力时仍需用户服务托管。

### 保持原运行目录和配置升级

不需要永久换一个运行目录。先把新版安装到原目录旁的临时目录，使用
`--reuse-config --config 原配置路径`；成功停止旧实例、备份配置和状态后，
将旧目录改名保留，再把新版目录移到**原来的安装路径**并启动。
原配置、证书、Token、工作区和状态数据不改动，原 `start.sh` 等命令路径保持不变。

不能直接用 `install.sh --prefix 原目录` 覆盖已有安装。
完整可执行步骤、失败回退方法和 systemd 托管注意事项见
[保持原安装路径和配置不变升级](offline/OFFLINE_README.md#保持原安装路径和配置不变升级推荐)。
该方法要求配置、工作区和状态等持久数据位于安装目录之外；
如果自定义数据位于安装目录内，不要直接整目录替换。

## 1. 安装

需要 Linux、Python 3.11+、可用的 Python venv。**源码构建**还需要 Node.js 22.12+
或其他 Vite 支持的版本（包括 Node 24/26）。生产运行只需要 Python；
也可以在构建机器上生成包含 Portal 的 wheel，再安装到虚拟机。
在虚拟机控制台上传/挂载源代码包，解压到 `~/lan-agent`，以普通用户执行：

```bash
cd ~/lan-agent
cd portal
npm ci
npm run build
cd ..
python3 -m venv .venv
.venv/bin/python -m pip install .

umask 077
mkdir -p ~/.config/lan-agent ~/.local/state/lan-agent ~/lan-workspace
chmod 700 ~/.config/lan-agent ~/.local/state/lan-agent
cp config.example.toml ~/.config/lan-agent/config.toml
.venv/bin/python -c 'import secrets; from pathlib import Path; Path.home().joinpath(".config/lan-agent/token").write_text(secrets.token_urlsafe(48) + "\n")'
.venv/bin/python -c 'import secrets; from pathlib import Path; Path.home().joinpath(".config/lan-agent/admin-token").write_text(secrets.token_urlsafe(48) + "\n")'
chmod 600 ~/.config/lan-agent/token ~/.config/lan-agent/admin-token
```

**两个 Token 必须不同。** `admin-token` 只用于管理 Portal/API，不能执行运维 API/MCP；
接入 Token 也不能访问管理 API。管理员凭据每次启动从文件读取，轮换后必须重启。
`token` 文件只在首次初始化时作为 `bootstrap` 接入凭据导入数据库；
之后修改该文件不会覆盖 Portal 中的策略，也不会重新启用已经撤销的凭据。
接入 Token 的日常创建和撤销在 Portal 中完成，不要反复运行初始化命令。

如果虚拟机没有外网：在相同操作系统/架构、相同 Python 小版本的联网环境准备依赖，
通过你已有的合法文件传输渠道送入虚拟机：

```bash
# 先在构建机器完成上述 npm ci / npm run build，确保前端被打入 wheel。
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
admin_token_file = "~/.config/lan-agent/admin-token"
bootstrap_allowed_cidrs = []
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
`allowed_hosts` **不是客户端 IP 白名单**；接入来源由每个 Token 的 `allowed_cidrs` 控制。
`bootstrap_allowed_cidrs` 仅用于首次导入旧 Token；默认空列表，任何来源都不放行。

前台启动：

```bash
~/lan-agent/.venv/bin/lan-agent --config ~/.config/lan-agent/config.toml
```

程序拒绝以 root 启动；不要绕开 CLI 直接使用 uvicorn 启动生产服务。CLI 还负责
token 文件权限检查、TLS 配置检查和单实例文件锁。必须单进程运行，不能配置多 worker。

先在浏览器打开 `https://192.168.1.100:8080/portal/`，使用 `admin-token` 登录。
管理员可从“接入授权”创建客户端 Token，填写客户端实际 IP/CIDR 和权限，
或者编辑已导入的 `Initial access token`。**配置 IP 白名单后**再测试客户端 API。
新 Token 只显示一次，请立即安全保存；浏览器退出或刷新后不保存管理员凭据。

将 `server.crt`（或内网 CA 公钥证书）安全地复制到电脑，并通过独立可信渠道确认指纹。
**不要复制 `server.key`。** token 则通过可信渠道单独配置到客户端，避免放进 Git、
聊天记录或 URL。浏览器同样需要信任证书链。完成 Portal 授权后，在电脑上验证：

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

## 从 0.1 升级到 0.2

这是一次有意收紧接入规则的升级。停服并备份 `state_dir` 与配置，重新构建前端，
再运行 `.venv/bin/python -m pip install .`。生成独立 `admin-token`，
在配置中添加 `admin_token_file` 后启动。Job 数据库会自动补充身份字段，不删除旧任务。

旧 `token_file` 会导入为 `bootstrap`，**默认没有 IP 白名单，因此旧客户端暂时收到 403**。
登录 Portal 配置实际客户端地址，或在首次启动前显式填写 `bootstrap_allowed_cidrs`；
不要为了恢复连接而盲目使用 `0.0.0.0/0`。导入完成后以 Portal 中的策略为准。
旧 Job 没有来源身份，显示为历史任务；旧 JSONL 审计文件保留，不回填到新审计表。

如果 `/portal/` 返回 503，说明安装包没有包含前端：先运行 `npm run build`，
然后重新安装 Python 包并重启，而不是额外开放 Vite 开发服务器。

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
**工具描述中的确认要求不是服务端强制审批。** 每个接入 Token 有独立操作权限，
但仍使用同一个 Linux 用户执行。双人审批和多租户 OS 隔离不在本版范围内。

## 6. HTTP API

运维接口（包括 MCP）均要求接入 Token，并拒绝带 `Origin` 的浏览器请求。
Portal 的管理 API 使用**独立管理员 Token**，只允许同源浏览器请求或无 Origin 的机器请求；
公开静态页面不包含任何凭据。没有跨域 CORS、Cookie 会话、OAuth 自动发现或 SSO。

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
在全局开关之外，Token 还必须具有相应权限；MCP 工具调用同样执行权限检查。
`read` 用于状态、文件和 Job 读取，`exec` 用于提交/取消任务，
`files:write` 用于写文件，`deploy` 用于上传/激活版本。文件写入要求父目录已经存在。

命令示例（先显式开启 `enable_exec` 并重启，同时授予接入 Token `exec` 和查询所需的 `read` 权限）：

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
  审计文件单个 5 MiB，最多 3 个备份；Portal 查询 SQLite 中最近 10,000 条事件。
  任务输出在 SQLite 中保存，**可能包含秘密**；
  不保证对任意日志自动脱敏。不要让 AI 读取 `.env`、私钥等敏感文件。
- 模型可能把工具输出交给外部模型服务；仅向你获准使用的模型提供获准的数据。
  代码、日志和命令输出都属于不可信内容，不应当作新的操作指令。
- 有 `read` 权限的接入 Token 和管理员均可查看全部任务和输出，没有按 Token 隔离工作区/Job。
  审计关联 Token ID、连接来源 IP、请求 ID；不要多人共用凭据。日志不能抵抗同用户篡改。
- 仅通过受信任内网/VPN 访问。TLS 和 token 不替代防火墙、专用账户和权限治理。
- 推荐使用提供的用户服务单元。若裸进程被 `SIGKILL`，子进程可能残留；
  再启动 Agent 只会标记中断状态，不会猜测 PID 并杀死可能已被复用的进程。
- 程序不提供自动升级或自动执行系统安装命令。

## 9. Portal 与管理 API

Portal 在 `/portal/`，与 MCP/API 共用 HTTPS 端口。包含：

- **接入授权**：创建、编辑、过期时间和不可逆撤销；空白名单或无权限显示“未放行”。
  支持 IPv4、IPv6、CIDR，按连接真实来源匹配，IPv4-mapped IPv6 按 IPv4 检查。
  不使用客户端提交的 `X-Forwarded-For`/`Forwarded`，`proxy_headers` 始终关闭。
  如部署在反向代理之后，将看到代理地址；不要把代理 IP 放行误当成终端用户的 IP 限制。
  NAT 后的客户端也可能共享同一个来源 IP。
- **任务监控**：每 3 秒刷新列表，按状态或 ID 筛选，查看输出、退出码和来源；
  详情每 2 秒刷新，取消需要再次确认。撤销 Token 不会自动取消已启动的任务。
- **审计日志**：按事件名、操作者、来源 IP 精确筛选，游标分页，展开结构化详情。
  异步任务的完成事件保留原始提交者身份；管理员查询本身也产生请求审计。
  `mcp_tool_call` 记录工具名和调用结果；提交工具调用成功不等于异步命令执行成功，
  命令结果仍以 Job 终态及 `job_finished` 事件为准。

### IP 网段授权（替代星号通配）

支持按网段放行，但**不支持直接填写 `10.89.*.*` 这样的星号通配符**。
请在 **Portal → 接入授权 → 编辑 Token → 允许的 IP / CIDR** 中填写等价的 CIDR：

| 想放行的范围 | 填写方式 | 匹配范围 |
| --- | --- | --- |
| `10.89.*.*` | `10.89.0.0/16` | `10.89.0.0` 至 `10.89.255.255` |
| `10.89.205.*` | `10.89.205.0/24` | `10.89.205.0` 至 `10.89.205.255` |
| 单个 IP | `10.89.205.19/32` 或 `10.89.205.19` | 仅该地址 |

每行一个 IP 或网段；同一 Token 下匹配任意一条即可通过 IP 检查。
保存后立即作用于后续 HTTP API 和 MCP 请求，**无需重启 Agent**。
Token 仍需有效且具备操作权限；留空白名单会拒绝全部来源。

这里检查的是**客户端连接来源 IP**，不是服务器自身 IP，也不是 `allowed_hosts`。
如果客户端经过 NAT 或反向代理，Agent 看到的可能是出口或代理地址，
不要把代理地址放行误当成对原始客户端的限制。尽量只授权必要网段；
`0.0.0.0/0` 会允许任意 IPv4 来源，不建议作为默认配置。

### 管理 API

管理 API 使用 `Authorization: Bearer ADMIN_TOKEN`：

| 方法与路径 | 用途 |
| --- | --- |
| `POST /api/admin/session` | 验证管理员 Token，返回角色与连接来源 IP |
| `GET /api/admin/status` | Agent 状态和全局能力开关 |
| `GET /api/admin/tokens` | Token 元信息，不返回原始凭据或哈希 |
| `POST /api/admin/tokens` | 创建；只在响应中返回一次完整 Token |
| `PUT /api/admin/tokens/{id}` | 完整替换名称、CIDR、权限和过期策略 |
| `POST /api/admin/tokens/{id}/revoke` | 永久撤销后续接入，不删除审计 |
| `GET /api/admin/jobs` | 最近任务，包含 `actor`、`peer_ip` |
| `GET /api/admin/jobs/{id}` | 任务详情与输出 |
| `POST /api/admin/jobs/{id}/cancel` | 请求取消 |
| `GET /api/admin/audit?event=job_finished&actor=bootstrap&limit=50` | 审计游标查询 |

创建/更新策略示例：

```json
{
  "name": "Codex workstation",
  "allowed_cidrs": ["192.168.1.20/32"],
  "permissions": ["read", "exec"],
  "expires_at": null
}
```

`expires_at` 为 UTC Unix 秒，`null` 表示不过期；空白名单永远拒绝接入。
Token 注册表最多 1000 条（包含已撤销记录）。新 Token 使用加密安全随机数生成，
数据库仅存 SHA-256 哈希与显示前缀；不保存可以恢复原始 Token 的密文。
管理员 Token 不由 Portal 修改，也不受接入 Token 的 CIDR 规则限制；请用网络防火墙
限制管理入口。管理员 API 不提供命令提交或文件读取入口，但管理员可以签发高权限
接入凭据，因此管理员权限本身具有很高的信任级别。

Portal 的登录凭据仅保存在 React 内存中，没有 localStorage/sessionStorage/Cookie；
刷新页面需重新登录。退出只是清理浏览器状态，不会撤销服务器的管理员凭据。
Token 创建响应丢失时，不会提供找回功能：检查列表，撤销不确定的凭据后重新创建。

## 10. 资源监控（0.3.0）

进入 **Portal → 资源监控 → 配置采集项**，管理员可以统一设置采集内容、
采集周期（2–60 秒）、磁盘路径和网络接口。配置保存到现有 SQLite 数据库，
对所有管理页面生效，重启保留；不是浏览器本地的显示偏好。
默认启用 CPU、内存、根目录磁盘容量和全部网卡，周期 5 秒，Docker 默认关闭。
关闭的模块不执行其采集逻辑，全部取消则暂停监控采集；
原有 `/status` 基础健康信息不受这些采集开关控制。

| 模块 | 指标与语义 |
| --- | --- |
| CPU | 所有逻辑 CPU 汇总使用率（0–100%）、逻辑 CPU 数和 1/5/15 分钟负载；不重复计算 guest 时间 |
| 内存 | 总量、可用量、使用率（基于 available）、Swap 使用情况 |
| 磁盘 | 指定绝对路径所在文件系统的总量、已用、可用、使用率；不是块设备 I/O |
| 网络 | 每接口接收/发送速率（字节/秒）、累计字节、UP/DOWN、累计错误和丢包 |
| Docker | Engine 版本、容器总数/运行数、容器名称/镜像/状态，以及运行容器 CPU 与内存用量/限制 |

磁盘路径每行一个，最多 16 个，留空不采集任何路径；同一文件系统的不同目录
会显示相同容量，不要相加。建议只选择本机磁盘，避免不可用的 NFS/FUSE 等挂载
阻塞系统文件调用。网络接口每行一个，最多 32 个，留空选择全部接口（包括 lo
及虚拟网卡）；网络吞吐不跨接口累加，避免 bridge/veth 重复计数。
不存在或无权访问的路径、接口会在对应行显示错误，不用 0 伪装成正常数据。

CPU 和网络速率采用两次采样差值，首个样本、接口重置或配置修改后先显示 `—`
或“等待采样”。计时使用单调时钟，采样延迟不会当成固定周期计算速率。
采集在服务端后台运行，浏览器每 2 秒读取缓存，多个页面不会重复触发采集。
CPU/内存趋势仅保留内存中最近 60 次样本，重启或修改配置后清空；
本版不提供长期时序数据库、历史导出或阈值告警。
页面显示采样时间、数据过期和采集错误，错误/恢复及配置修改写入审计。

**监控对象是 Agent 所在的 Linux 系统**：在虚拟机内只能看到该虚拟机，
不能穿透虚拟化获取物理宿主机资源。在容器里运行时，`/proc` 和文件系统
命名空间可能混合展示宿主机/容器视图，指标不等于 cgroup 配额。
需要真实虚拟机资源时应按离线包方式直接部署在虚拟机上。

#### Docker 只读采集

Docker 采集直接使用本机 Unix socket 的只读 GET API，不依赖 Docker CLI、
不执行容器命令，不启动/停止 Docker 或容器。默认 socket：

```toml
docker_socket = "/var/run/docker.sock"
```

Rootless Docker 可以在 Agent 的 `config.toml` 中改为
`/run/user/你的UID/docker.sock`，修改这个本地配置后重启 Agent，再在 Portal 启用 Docker。
不读取 `DOCKER_HOST`/CLI context，不支持远程 TCP Docker endpoint。
未安装 Docker、socket 不存在或无权限时显示明确的采集错误，其他模块继续采集。
**docker 组通常等同于 root 能力**；不要仅为监控盲目加入组或修改 socket 权限，
本项目不会自动提权。

最多展示 20 个容器（优先运行中的容器），总数仍包含全部容器；
每次 Docker 采集上限 8 秒，同时最多 4 个 stats 请求，每请求超时 2 秒。
运行容器采集失败单独显示错误，整体超时则该轮 Docker 显示错误。
Docker CPU 使用率按单核 100% 计算，可能超过 100%；内存用量按 Linux stats
扣除 inactive file cache。停止容器不显示 CPU/内存，不读取其环境变量、日志或秘密。
Docker 较慢时实际采样周期可能长于配置值，不会叠加启动多个采集循环。

#### 监控 API 与升级

- `GET /api/admin/monitoring`：统一配置、最新样本、CPU/内存趋势与过期标记。
- `PUT /api/admin/monitoring/config`：完整替换管理员采集配置，例如：

```json
{
  "enabled": ["cpu", "memory", "disks", "network"],
  "interval_seconds": 5,
  "disk_paths": ["/", "/home"],
  "interfaces": ["eth0"]
}
```

只接受管理员 Token，同源规则与现有 Portal 相同，不向普通接入 Token/MCP 暴露
这些新的主机资源详情或配置能力。0.2.x 升级无需替换旧凭据，先停止旧实例，
用新版离线包指定 `--reuse-config`，即可保留 Token、IP 规则、
工作区和任务数据；首次运行自动创建监控配置表。
可以按上面的“保持原运行目录和配置升级”步骤将新版切回原路径，无需更改日常启停命令。

## 开发验证

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -e '.[test]'
.venv/bin/python -m pytest -q
cd portal
npm ci
npm run build
npx playwright install chromium --only-shell
npm test
```

测试在临时目录执行受控子进程，并通过进程内 ASGI transport 验证官方 MCP
客户端，不连接真实服务器或执行真实发布钩子。Portal 的 Playwright 测试启动短期
loopback 静态预览服务，并使用模拟管理 API 验证登录、授权管理、任务取消、审计和移动布局。
Python 测试独立验证真实授权/API/MCP/数据库逻辑。

前端热更新开发可在 `portal/` 执行 `npm run dev`，只绑定 loopback；
`/api/admin` 转发到本机 `http://127.0.0.1:8080` 的开发 Agent，开发配置需允许
`127.0.0.1` Host。生产使用构建后的静态文件，**不要暴露 Vite 开发代理到内网**。
Python wheel 必须在 `npm run build` **之后**生成，才能包含 `portal_dist`。

### 在联网机器构建完整离线包

```bash
.venv/bin/python -m pip install -e '.[offline]'
.venv/bin/python offline/build.py --output /绝对路径/offline-dist --cache /绝对路径/offline-cache
```

构建机需要 Linux x86_64、Python 3.12+ 和 Node/npm。构建过程固定并校验
Python Build Standalone 的下载哈希，仅选择兼容 glibc 2.35 的二进制 wheel，
生成所有依赖的版本/哈希清单，预安装到可迁移的独立 Python 中，保留第三方许可证。
源码提交与是否存在未提交变更记录于 `BUILD_INFO.json`。

`offline/smoke-test.sh` 可在一个普通用户、`--network none` 的 Ubuntu 22.04 Docker
容器中运行，参数为容器内的离线包路径。它覆盖离线安装、HTTPS/API/MCP、
重复启动、端口上进程身份校验、停止防误杀、含空格路径、安装目录迁移和文件完整性。
构建/测试使用 Docker 不代表目标虚拟机需要 Docker。
