# CentOS 7 Core / x86_64 离线安装

适用 CentOS Linux 7 (Core)、x86_64、glibc 2.17。
包内包含独立 Python 3.12.16、全部 Python 运行依赖、已构建的 Portal、
安装和启停脚本、依赖 wheel、哈希清单和第三方许可证。
不使用或修改系统 Python 3.10.13，不需要联网、pip、Node.js 或编译器。
仍依赖目标机的 Linux 内核与基础 glibc 库；不安装或替换系统 glibc。
不能使用 Ubuntu x86_64 包替代本包，Ubuntu 包的 glibc 下限不同。

## 校验、安装与启停

从 `offline-downloads` 分支下载以下两个文件，通过可信渠道传入服务器。
私有仓库需要登录后使用文件页的 **Download raw file**，不要保存 HTML 页面。

```bash
sha256sum -c lan-ops-agent-0.3.1-centos7-x86_64.tar.gz.sha256
tar -xzf lan-ops-agent-0.3.1-centos7-x86_64.tar.gz
cd lan-ops-agent-0.3.1-centos7-x86_64
./install.sh --server-name 10.98.23.37 --port 8080
~/lan-ops-agent/start.sh
~/lan-ops-agent/status.sh
~/lan-ops-agent/stop.sh
```

使用普通用户，不使用 sudo。替换示例 IP 为管理电脑实际访问的服务器地址。
安装和解压目录必须分开，建议至少预留 1 GB 空间，另留工作区、日志和备份空间。
可使用 `--prefix "$HOME/自定义目录"`、`--config /绝对路径/config.toml`、
`--bind 网卡IP` 和 `--port 非特权端口`。安装程序拒绝覆盖已有程序目录或凭据。
安装不会自动启动服务；启动必须通过 HTTPS 身份健康检查才会报告成功。

首次安装在 `~/.config/lan-agent/` 生成配置、独立管理员 Token、接入 Token 和
一年有效期的自签名证书。包内没有预置秘密，默认只读、空接入 IP 白名单。
在可信电脑配置信任 `server.crt` 公钥证书，然后访问
`https://服务器IP:8080/portal/`。管理员 Token 在服务器本地查看：

```bash
cat ~/.config/lan-agent/admin-token
```

不要传输 `server.key` 或关闭客户端证书校验。正式环境建议使用内网 CA 证书。
在 Portal 为接入 Token 配置权限和来源 IP/CIDR，例如 `10.89.*.*` 写为
`10.89.0.0/16`。空白名单拒绝接入。管理员 Token 不用于 MCP。
命令执行、文件写入及发布仍需要在配置中显式开启对应能力并重启。
CPU、内存、磁盘、网络及可选 Docker 监控、Job 和审计功能与前两版一致。
Docker 无权限时显示错误，不提权，也不自动安装 Docker。

工作区由 `config.toml` 的 `workspace` 指定，需为当前用户可访问的路径；
它不是 OS 沙箱。授予命令执行权限意味着允许使用该 Linux 用户的全部权限。

## 保持原路径和配置升级

仅针对已安装的离线版本。以下使用默认布局；自定义路径先调整变量。
配置、工作区、证书、状态及应用数据必须在程序目录外，程序目录不能是软链接。
如果由 systemd 等托管，应先停托管器，避免自动重启，切换后仍使用原托管器；
不要混用托管器和 `start.sh`。

校验并解压新版到 `$HOME` 后执行：

```bash
(
set -eu
umask 077
APP="$HOME/lan-ops-agent"
CONFIG_DIR="$HOME/.config/lan-agent"
STATE="$HOME/.local/state/lan-agent"
BUNDLE="$HOME/lan-ops-agent-0.3.1-centos7-x86_64"
STAMP="$(date +%Y%m%d-%H%M%S)"
NEXT="${APP}.next-0.3.1"
BACKUP="${APP}.backup-${STAMP}"
DATA_BACKUP="${APP}.data-backup-${STAMP}"
test -d "$APP"
test ! -L "$APP"
test -d "$STATE"
test ! -e "$NEXT"
test ! -e "$BACKUP"
test ! -e "$DATA_BACKUP"
"$BUNDLE/install.sh" --prefix "$NEXT" --reuse-config --config "$CONFIG_DIR/config.toml"
"$APP/stop.sh" --timeout 1300
mkdir -m 700 "$DATA_BACKUP"
cp -a "$CONFIG_DIR" "$DATA_BACKUP/config"
cp -a "$STATE" "$DATA_BACKUP/state"
printf 'Program backup: %s\nData backup: %s\n' "$BACKUP" "$DATA_BACKUP"
mv -T "$APP" "$BACKUP"
if ! mv -T "$NEXT" "$APP"; then
  mv -T "$BACKUP" "$APP"
  echo "Directory switch failed; old program restored. Inspect before restarting." >&2
  exit 1
fi
"$APP/start.sh"
"$APP/status.sh"
)
```

原路径、配置、证书、Token、工作区及状态数据库保持不变。
不要覆盖正在运行的 Python 文件，不要在服务运行时备份 SQLite。
如果新版启动失败，检查日志，停止实例后切回程序备份：

```bash
(
set -eu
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

回退不自动覆盖数据库，避免丢失升级后的操作记录。保留备份，确认稳定后再清理。
日志在 `~/lan-ops-agent/logs/agent.log`，默认状态在 `~/.local/state/lan-agent`。

## 旧内核与安全边界

停止命令校验 UID、启动时间、命令行和配置路径，默认发送 SIGTERM 等待 60 秒，
可用 `stop.sh --timeout 1300` 等待长发布回滚；不会自动 SIGKILL。
支持 pidfd 时使用稳定进程句柄；旧内核不支持时明确警告，使用身份检查后
`kill(PID, SIGTERM)`。后者仍有极小的 PID 复用竞争窗口，不具备 pidfd 的原子保证。
EPERM 权限拒绝不会被当成“不支持”绕过。

后台启动不保证开机启动或退出登录后常驻。SELinux、防火墙、noexec 和用户服务策略
应由管理员按环境处理，本包不会自动关闭或修改它们。
CentOS 7 已结束生命周期，安装包兼容性不能替代操作系统安全更新。
请限制在受控内网，规划系统升级。

## 完整性与验证范围

外部 SHA-256 用于传输校验，不是数字签名，应从可信仓库获取。
安装时还检查内部清单。`BUILD_INFO.json` 记录目标、源码提交及运行时来源，
`requirements.lock` 固定依赖版本与 wheel 哈希，`licenses/` 和 `.dist-info/`
保留第三方许可证。

发布验证使用 CentOS 7 x86_64 / glibc 2.17 用户空间、断网普通用户容器，
但容器共享构建机内核，不代表已在真实 CentOS 7 旧内核或你的服务器上验证。
旧内核停止回退分支有独立测试。首次部署仍需确认实际内核、网卡、Docker socket、
SELinux 与防火墙行为。
