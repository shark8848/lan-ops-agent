# Ubuntu 22.04 离线安装包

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

## 包的完整性与许可证

外部 `.sha256` 用于传输校验；请从你信任的 GitHub 发布页获取，不要把它当作数字签名。
安装时还检查包内文件清单。`BUILD_INFO.json` 记录 Python 来源、源码提交和依赖版本；
`requirements.lock` 固定全部 Python 应用依赖的版本与 wheel SHA-256。
Python 的上游元数据和许可证位于 `licenses/python-runtime/`，
前端依赖许可证位于 `licenses/frontend/`，Python 依赖许可证保留在 wheel 及安装的
`.dist-info` 目录中。离线包内的运行时来自 Astral Python Build Standalone 官方发布。
