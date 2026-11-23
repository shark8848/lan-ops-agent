# 离线安装包

本分支保存独立下载文件；CentOS ARM64 和 x86_64 发布均未修改 `main`，已有安装包继续保留。
请按操作系统和 CPU 架构选择，不能混用。私有仓库下载需要登录有权限的 GitHub 账户，
打开文件后使用 **Download raw file** 下载，不要保存 GitHub 的 HTML 预览页面。

## CentOS 7 Core / x86_64：0.3.1

适用 **x86_64 / glibc 2.17**，与 Ubuntu 包虽然架构相同，但 glibc 下限不同，
不能混用。内置 Python 3.12.16、全部运行依赖和 Portal，不使用或修改系统 Python 3.10.13。
安装和启停步骤与另外两个平台一致，无需联网、Node.js、pip 或编译器。

- [CentOS 7 x86_64 安装包（约 52 MiB）](lan-ops-agent-0.3.1-centos7-x86_64.tar.gz)
- [SHA-256 校验文件](lan-ops-agent-0.3.1-centos7-x86_64.tar.gz.sha256)
- [安装、自定义目录、保留配置升级及回退说明](CENTOS7_X86_64.md)
- [对应源码和构建脚本](lan-ops-agent-0.3.1-centos7-x86_64-source.tar.gz) / [源码校验文件](lan-ops-agent-0.3.1-centos7-x86_64-source.tar.gz.sha256)

源码快照对应构建提交 `ce1db6d431523ae6d1e36f6d48eb20a6b745358a`，未推送到 `main`。
安装包 SHA-256：

```text
6e7cabaedbb56a9668126c704fad18618ea17423b916379b58bf3ead761c0025
```

使用普通用户执行，将 IP 替换为管理电脑实际访问的服务器地址：

```bash
sha256sum -c lan-ops-agent-0.3.1-centos7-x86_64.tar.gz.sha256
tar -xzf lan-ops-agent-0.3.1-centos7-x86_64.tar.gz
cd lan-ops-agent-0.3.1-centos7-x86_64
./install.sh --server-name 10.98.23.37 --port 8080
~/lan-ops-agent/start.sh
~/lan-ops-agent/status.sh
~/lan-ops-agent/stop.sh
```

默认安装到 `~/lan-ops-agent`，可用 `--prefix` 指定。已有安装请按说明使用
`--reuse-config` 和同路径切换，不要覆盖运行中的程序。默认只读、接入 IP 白名单为空。
Portal 地址为 `https://服务器IP:8080/portal/`；需信任本地生成的 `server.crt`，
管理员 Token 位于 `~/.config/lan-agent/admin-token`，不要关闭证书校验。

**验证范围：** 在断网、普通用户的原生 CentOS 7 x86_64 / glibc 2.17 容器完成
安装、启动/停止、重复启动、进程身份防误杀、HTTPS/API/MCP、目录迁移、
复用配置升级及包完整性检查；CPU/内存/磁盘/网卡采集原语通过。
15 个 ELF 文件均为 x86_64，所需 glibc 最高版本为 2.17。
模拟 pidfd 的 ENOSYS 后，也实际停止了服务；安装/旧内核兼容单元测试共 8 项通过。
容器共享构建机内核，不代表已在真实 CentOS 7 旧内核或用户服务器验证。
CentOS 7 已结束生命周期，本包不能代替系统安全更新。

## CentOS 7 AltArch / ARM64：0.3.1

适用 **aarch64 / glibc 2.17**，内置 Python 3.12.16、31 个应用依赖 wheel、
构建后的 Portal 和安装/启停脚本。不使用或修改系统 Python 3.12.3，无需联网安装依赖。

- [ARM64 安装包（约 47 MiB）](lan-ops-agent-0.3.1-centos7-aarch64.tar.gz)
- [SHA-256 校验文件](lan-ops-agent-0.3.1-centos7-aarch64.tar.gz.sha256)
- [安装、自定义路径、保留原目录升级及回退说明](CENTOS7_AARCH64.md)
- [对应源码及构建脚本快照](lan-ops-agent-0.3.1-source.tar.gz) / [源码校验文件](lan-ops-agent-0.3.1-source.tar.gz.sha256)

源码快照对应 `BUILD_INFO.json` 中记录的本地构建提交
`6db46008e451e4d7d1f5af273db356ef54261846`，该源码提交未推送到 `main`。
安装包 SHA-256：

```text
79a4b16c0cc30d731c4b44d0953eb937778ac83a3bae05af2332f1e93dd03d77
```

将包和校验文件传入服务器后，使用普通用户按与 Ubuntu 版相同的步骤安装：

```bash
sha256sum -c lan-ops-agent-0.3.1-centos7-aarch64.tar.gz.sha256
tar -xzf lan-ops-agent-0.3.1-centos7-aarch64.tar.gz
cd lan-ops-agent-0.3.1-centos7-aarch64
./install.sh --server-name 10.86.25.147 --port 8080
~/lan-ops-agent/start.sh
~/lan-ops-agent/status.sh
~/lan-ops-agent/stop.sh
```

将 IP 替换为管理电脑实际访问的服务器地址。默认目录为 `~/lan-ops-agent`，
可以使用 `--prefix` 自定义。已有安装不能直接覆盖，使用说明中的
`--reuse-config` 和同路径切换步骤，保留原配置、工作区、Token 和状态数据库。
访问 `https://服务器IP:8080/portal/`，先在可信电脑配置信任本机生成的 `server.crt`；
管理员 Token 位于 `~/.config/lan-agent/admin-token`。

**验证范围：** 47 项 Python 测试通过；包内 15 个 ELF 文件均为 ARM64，所需 glibc
最高版本为 2.17。在断网、普通用户的 CentOS 7 ARM64 用户空间模拟环境执行了安装、
依赖检查、HTTPS、Portal、授权、ARM shell 任务、MCP、监控及复用配置安装。
这不是在真实 CentOS 7 旧内核上的验证。QEMU 不支持部分网卡 ioctl，并改变进程
命令行；原生启停身份检查未为模拟器放宽。旧内核 pidfd 回退行为、风险和首次部署
检查项详见安装说明。CentOS 7 已结束生命周期，本包不能替代系统安全更新。

## Ubuntu 22.04 / x86_64：0.3.0（原版本保留）

目标环境：Ubuntu 22.04、x86_64、glibc 2.35 或兼容版本，使用普通用户安装。
包内包含 CPython 3.12.16、全部 Python 运行依赖、已构建的管理 Portal、
修复用 wheel 文件、带哈希的依赖清单和第三方许可证。
不依赖服务器的 Python、pip、venv、Node.js、npm、OpenSSL 命令行程序或外网。
仍然依赖 Linux 内核和 Ubuntu 自带的基础 libc 库；它不是完整操作系统镜像。
建议预留至少 1 GB 磁盘空间。启动/停止命令要求 Linux `/proc` 和 pidfd（Ubuntu 22.04 默认内核支持）。

## 1. 校验、解压与安装

把 `.tar.gz` 和同名 `.sha256` 文件一起传到虚拟机。先校验：

```bash
sha256sum -c lan-ops-agent-0.3.0-ubuntu22.04-x86_64.tar.gz.sha256
tar -xzf lan-ops-agent-0.3.0-ubuntu22.04-x86_64.tar.gz
cd lan-ops-agent-0.3.0-ubuntu22.04-x86_64
./install.sh --server-name 192.168.1.100 --port 8080
```

将示例 IP 替换成电脑实际访问这台虚拟机所用的 IP/域名。默认监听 `0.0.0.0`；
可以用 `--bind 具体网卡IP` 限制监听网卡。不要使用 sudo。

默认安装到 `~/lan-ops-agent`，也可指定 `--prefix /你有写权限的目录`。
安装路径必须与解压目录分开。安装程序拒绝覆盖已有安装目录、凭据或配置，
失败时会保留 `INSTALL_INCOMPLETE` 标记并拒绝启动，需先检查错误。

首次安装本地生成：

```text
~/.config/lan-agent/config.toml
~/.config/lan-agent/admin-token
~/.config/lan-agent/token
~/.config/lan-agent/server.crt
~/.config/lan-agent/server.key
```

随机 Token 和私钥不会预先打进安装包。默认功能只读，接入 Token 的 IP 白名单为空，
因此 API/MCP 客户端在管理员授权前不能接入。安装不自动启动服务。
证书为一年有效期的自签名证书，需在到期前更换。正式环境推荐替换为内网 CA 签发的证书。

## 2. 启动、停止、状态

```bash
~/lan-ops-agent/start.sh
~/lan-ops-agent/status.sh
~/lan-ops-agent/stop.sh
```

`start.sh` 在后台启动，并在 HTTPS 管理 API 通过健康检查后才报告成功。
重复启动不会再创建实例。`status.sh` 只有进程身份和 API 健康检查都通过才返回 0，
未运行返回 3，配置或健康异常返回 1。

`stop.sh` 校验进程 UID、启动时间、命令行和配置路径，并通过 Linux pidfd 精确发送
SIGTERM，避免误杀 PID 被复用后的其他进程。它等待优雅关闭，**不会自动 SIGKILL**。
没有对应进程时停止命令仍返回成功，但不会向任何进程发送信号。

长时间发布/回滚可能需要更多等待时间：

```bash
~/lan-ops-agent/stop.sh --timeout 1300
~/lan-ops-agent/start.sh --timeout 60
```

停止默认等待 60 秒，启动默认等待 30 秒；超时会明确返回非零。
重启使用 `stop.sh && start.sh`，只有成功停止后才启动。
不要通过安装目录内的 `python/bin/lan-agent` 绕开管理命令，否则这些命令无法跟踪该进程。

后台运行不等于开机启动；某些系统会在用户退出登录时清理用户全部进程。
需要可靠常驻或开机启动时，仍需 systemd 用户服务和适当的 linger 策略，
相关配置见项目 README。安装程序不修改系统服务、登录策略、防火墙或系统 Python。

## 3. 登录 Portal 和配置接入

```text
https://你的服务器IP:8080/portal/
```

在服务器本地查看管理员 Token：

```bash
cat ~/.config/lan-agent/admin-token
```

将 `server.crt` 公钥证书通过可信渠道送到电脑并验证指纹，配置浏览器/客户端信任。
不要复制 `server.key`，不要关闭证书校验。

用独立管理员 Token 登录 Portal，创建接入 Token 或编辑 `Initial access token`，
填写客户端的 IP/CIDR 白名单和必要操作权限。管理员 Token 不能直接用于 MCP。
命令执行、文件写入和发布仍需在 `config.toml` 中显式开启相应全局开关，然后重启。
接入 Token 可以通过 Portal 即时修改和撤销，不需重启。

### IP 网段授权（替代星号通配）

**不支持直接填写 `10.89.*.*`**，请使用等价 CIDR。在
**Portal → 接入授权 → 编辑 Token → 允许的 IP / CIDR** 中填写：

| 想放行的范围 | 填写方式 |
| --- | --- |
| `10.89.*.*` | `10.89.0.0/16` |
| `10.89.205.*` | `10.89.205.0/24` |
| 单个 IP | `10.89.205.19/32` 或 `10.89.205.19` |

每行一个 IP 或网段，匹配其中任意一条即可通过 IP 检查。
保存后立即作用于后续 HTTP API 和 MCP 请求，**无需重启 Agent**；
Token 仍需有效且具备操作权限。空白名单拒绝全部来源。

白名单限制的是**客户端连接来源 IP**，不是服务器自身 IP，也不是配置中的
`allowed_hosts`。经过 NAT 或反向代理时，看到的可能是出口或代理地址，
不能把放行代理误认为限制了原始客户端。只放行必要网段，
避免使用允许任意 IPv4 来源的 `0.0.0.0/0`。

这些权限是协议层控制，不是 OS 沙箱；有命令执行能力的客户端可能读取同一用户的
管理凭据，只能向可信客户端开放此能力。

## 4. 日志与升级

0.3.0 增加 **Portal → 资源监控**：CPU、内存、磁盘容量、网卡流量和可选的 Docker
容器监控。新增的 `psutil` 等依赖已在包中，目标机无需安装软件。
点击“配置采集项”可统一选择采集内容、2–60 秒周期、磁盘路径和网络接口；
设置持久化到服务器并即时生效。默认每 5 秒采集 CPU/内存、`/` 容量和全部网卡，
Docker 默认关闭。CPU/网络速率需两次采样，CPU/内存趋势保留最近 60 次，重启后清空。

Docker 仅访问本机 Unix socket，默认 `/var/run/docker.sock`；无权限时显示错误，
不自动提权。Rootless Docker 可在 `config.toml` 设置
`docker_socket = "/run/user/你的UID/docker.sock"` 并重启。
即使只读调用，赋予 Docker socket 权限本身仍有高权限风险。
虚拟机内监控的是该虚拟机，不是物理宿主机；不提供阈值告警或长期历史。
详细指标定义和限制见包内项目 `README.md` 的“资源监控”章节。

```bash
tail -n 100 ~/lan-ops-agent/logs/agent.log
```

管理脚本的 PID 元数据在安装目录 `run/`，Agent 的任务、审计和版本数据仍在配置的
`state_dir`（默认 `~/.local/state/lan-agent`）。不要删除状态目录来解决启动问题。
管理脚本输出日志追加写入 `logs/agent.log`，需按实际磁盘情况归档；
Agent 自身的 `audit.jsonl` 有滚动保留限制。

已有配置升级时，先成功停止旧实例、备份配置和状态，再安装到新目录：

```bash
./install.sh --prefix "$HOME/lan-ops-agent-new" --reuse-config \
  --config "$HOME/.config/lan-agent/config.toml"
"$HOME/lan-ops-agent-new/start.sh"
```

`--reuse-config` 保留原有证书、Token、端口和能力开关，不生成或覆盖任何凭据。
0.1 的旧配置需要先增加独立 `admin_token_file`，详见项目 README 的迁移说明。
同时运行两个实例会被 Agent 的状态目录锁拒绝。

### 保持原安装路径和配置不变升级（推荐）

可以继续使用原来的 `~/lan-ops-agent/start.sh`、`stop.sh` 和 `status.sh`。
做法是**旁边准备新版，停机后切换回原路径**，不是覆盖正在使用的 Python 文件。
`install.sh` 有意拒绝覆盖已有目录，不能直接把 `--prefix` 指向现有安装路径。

以下示例从离线安装的 0.2.x 升级到 0.3.0，使用默认布局：

- 安装目录：`~/lan-ops-agent`。
- 配置、证书和 Token：`~/.config/lan-agent/`。
- 任务、授权、审计、监控设置及发布数据：`~/.local/state/lan-agent/`。
- 工作区：保留 `config.toml` 中原值，不改动工作区文件。

先确认 `config.toml` 中的实际路径。**这些持久化目录必须位于安装目录之外**；
如果工作区、配置、证书、应用文件或 `state_dir` 位于安装目录内，
不要直接执行下面的整目录切换，应先制定保留这些自定义内容的迁移步骤。
示例中的 `APP`、`CONFIG_DIR`、`STATE` 和 `BUNDLE` 请按实际情况修改。
安装目录应为真实目录，不是软链接；为新版和数据备份预留足够空间。

先下载、校验并解压 0.3.0 离线包到安装目录之外，再执行：

```bash
(
set -eu
umask 077
cd "$HOME"
APP="$HOME/lan-ops-agent"
CONFIG_DIR="$HOME/.config/lan-agent"
STATE="$HOME/.local/state/lan-agent"
BUNDLE="$HOME/lan-ops-agent-0.3.0-ubuntu22.04-x86_64"
STAMP="$(date +%Y%m%d-%H%M%S)"
NEXT="${APP}.next-0.3.0"
BACKUP="${APP}.backup-${STAMP}"
DATA_BACKUP="${APP}.data-backup-${STAMP}"

test -d "$APP"
test ! -L "$APP"
test -f "$CONFIG_DIR/config.toml"
test -d "$STATE"
test ! -e "$NEXT"
test ! -e "$BACKUP"
test ! -e "$DATA_BACKUP"

# 只安装到临时目录，不启动，不修改已有配置、Token 或证书。
"$BUNDLE/install.sh" --prefix "$NEXT" --reuse-config \
  --config "$CONFIG_DIR/config.toml"

# 必须成功停止后再备份 SQLite 和切换目录。
"$APP/stop.sh" --timeout 1300
mkdir -m 700 "$DATA_BACKUP"
cp -a "$CONFIG_DIR" "$DATA_BACKUP/config"
cp -a "$STATE" "$DATA_BACKUP/state"
printf '旧程序备份：%s\n数据备份：%s\n' "$BACKUP" "$DATA_BACKUP"

mv -T "$APP" "$BACKUP"
if ! mv -T "$NEXT" "$APP"; then
  mv -T "$BACKUP" "$APP"
  echo "新版目录切换失败，已恢复旧目录；请检查后手动启动。" >&2
  exit 1
fi
"$APP/start.sh"
"$APP/status.sh"
)
```

最终运行路径仍然是 `~/lan-ops-agent`，配置文件内容、工作区路径、端口、证书和
Token 均不变；新的 `installation.json` 继续指向同一个配置文件。
授权、任务和监控配置使用原来的状态数据库。旧程序及其 `logs/`、`run/`
保留在 `.backup-时间戳` 目录，新程序创建自己的运行日志和 PID 文件。
不要在未成功停止服务时复制 SQLite 数据作为备份。

上述命令遇到错误就停止，不会继续启动。若备份失败，旧目录尚未切换，可排查后
从原路径启动；若新版启动失败，检查 `~/lan-ops-agent/logs/agent.log`。
先确认新实例已停止，再按下面方式恢复旧程序（替换真实备份路径）：

```bash
(
set -eu
cd "$HOME"
APP="$HOME/lan-ops-agent"
BACKUP="$HOME/lan-ops-agent.backup-替换为实际时间戳"
FAILED="${APP}.failed-$(date +%Y%m%d-%H%M%S)"
test -d "$BACKUP"
test ! -e "$FAILED"
"$APP/stop.sh" --timeout 1300
mv -T "$APP" "$FAILED"
mv -T "$BACKUP" "$APP"
"$APP/start.sh"
"$APP/status.sh"
)
```

回退只切换程序，不自动覆盖当前配置或数据库，避免丢失升级后的操作记录。
如果确实需要恢复数据快照，必须在所有实例停止后另行确认；这会丢失备份之后的变化。
保留程序和数据备份，确认升级稳定后再按明确路径清理，不要删除整个状态目录。
将来的版本若包含不兼容数据库迁移，应遵循该版本说明，不能假定都可直接回退。

这些命令适用于通过离线包 `start.sh` 启动的实例。如果现有实例由 systemd 或其他
托管器运行，应先停止对应服务并确保切换期间不会自动重启，再使用原托管器启动；
不要混用托管服务与 `start.sh`。程序路径保持不变时通常无需修改托管器的启动路径。

## 包的完整性与许可证

外部 `.sha256` 用于传输校验；请从你信任的 GitHub 发布页获取，不要把它当作数字签名。
安装时还检查包内文件清单。`BUILD_INFO.json` 记录 Python 来源、源码提交和依赖版本；
`requirements.lock` 固定全部 Python 应用依赖的版本与 wheel SHA-256。
Python 的上游元数据和许可证位于 `licenses/python-runtime/`，
前端依赖许可证位于 `licenses/frontend/`，Python 依赖许可证保留在 wheel 及安装的
`.dist-info` 目录中。离线包内的运行时来自 Astral Python Build Standalone 官方发布。
