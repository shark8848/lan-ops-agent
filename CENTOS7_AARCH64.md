# CentOS 7 AltArch / ARM64 离线安装

适用：CentOS Linux 7 (AltArch)、aarch64、glibc 2.17。
安装包自带 ARM64 Python 3.12.16、全部 Python 运行依赖和构建后的 Portal。
不使用系统 Python 3.12.3，不需要联网、pip、Node、编译器或 OpenSSL 命令。
它依赖现有 Linux 内核及基础 glibc 库，不包含或修改系统 glibc。

CentOS 7 已结束生命周期；本安装包兼容它，但不能修复操作系统本身的漏洞。
建议在受控内网使用，并规划系统升级。不要将 Agent 暴露到公网。

## 安装与启停

同时下载安装包与 `.sha256`，通过可信渠道传入服务器。以普通用户执行：

```bash
sha256sum -c lan-ops-agent-0.3.1-centos7-aarch64.tar.gz.sha256
tar -xzf lan-ops-agent-0.3.1-centos7-aarch64.tar.gz
cd lan-ops-agent-0.3.1-centos7-aarch64
./install.sh --server-name 192.168.1.100 --port 8080
~/lan-ops-agent/start.sh
~/lan-ops-agent/status.sh
~/lan-ops-agent/stop.sh
```

替换示例 IP 为电脑实际访问服务器的地址，默认安装目录为 `~/lan-ops-agent`。
需要 1 GB 左右空闲空间以容纳解压包和安装目录；建议额外预留日志、工作区和备份空间。
不要使用 sudo，不要把 Ubuntu x86_64 的包安装到 ARM64 机器上。

首次安装在 `~/.config/lan-agent/` 本地生成配置、独立管理员 Token、接入 Token 和
一年有效期的自签名证书，包内没有预置秘密。默认只读、空接入 IP 白名单。
访问 `https://服务器IP:8080/portal/`，在可信电脑配置信任 `server.crt` 公钥证书，
使用 `cat ~/.config/lan-agent/admin-token` 查看本机管理员凭据并登录。
不要复制 `server.key`，不要关闭证书校验。

在 Portal 创建接入 Token 并设置 IP/CIDR；例如 `10.89.*.*` 应填写 `10.89.0.0/16`。
CPU、内存、磁盘、网络和可选 Docker 监控均包含在内。Docker 未安装或权限不足时
只显示错误，不尝试提权。工作区及所有功能的说明见包内 `README.md`。

## 旧内核停止行为

默认发送 SIGTERM 并最多等待 60 秒，长发布回滚可用 `stop.sh --timeout 1300`。
停止前检查 UID、PID 启动时间、命令行和配置路径，不使用按名称杀进程的命令，
也不自动强制 SIGKILL。

支持 pidfd 的内核使用 pidfd 精确定位进程。CentOS 7 旧内核可能不支持 pidfd：
此时明确打印警告，改用上述身份检查后的 `kill(PID, SIGTERM)` 并等待进程结束。
该兼容模式存在检查与发信号之间 PID 被复用的极小竞争窗口，**不等价于 pidfd
的原子防护**。受限环境禁止 pidfd（EPERM）不会被当成“不支持”而绕过。
需要更强生命周期管理时使用已获授权的 systemd 服务，或升级内核。

后台启动不保证开机启动或用户退出后常驻。SELinux、防火墙、目录 noexec 等限制
请由管理员按实际策略处理，本包不会自动关闭或修改这些安全机制。

## 保留运行目录及配置升级

与其他离线版本一致：使用 `--reuse-config --config 原配置路径` 安装到旁边的
临时目录；成功停止原实例、备份配置和 `state_dir` 后，将旧程序目录改名备份，
再将新版目录改名到原运行路径，最后用原路径的 `start.sh` 启动。
不要覆盖正在运行的 Python 文件，不要删除状态数据库。

以下示例使用默认目录，并假定新版已经解压到 `$HOME`。自定义路径请先调整变量。
该方法要求工作区、配置、证书和状态目录位于程序安装目录之外，程序目录不是软链接；
持久数据位于安装目录内时不能直接整目录替换。如果由 systemd 等托管，先停止托管服务，
确保不会自动重启，完成切换后使用原托管器启动，不要混用 `start.sh`。

```bash
(
set -eu
umask 077
APP="$HOME/lan-ops-agent"
CONFIG_DIR="$HOME/.config/lan-agent"
STATE="$HOME/.local/state/lan-agent"
BUNDLE="$HOME/lan-ops-agent-0.3.1-centos7-aarch64"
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

如果新版启动失败，检查日志，确认停止后切回备份程序；将 `BACKUP` 替换成实际路径：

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

回退只切换程序，不自动恢复数据库快照，以免丢失升级后的操作记录。
不要在服务运行时复制 SQLite 作为备份，也不要删除整个状态目录。

日志：`~/lan-ops-agent/logs/agent.log`。
运行数据：默认 `~/.local/state/lan-agent`。
全新安装程序不会自动启动服务，升级不会覆盖原有 Token、证书、IP 白名单或工作区配置。

## 完整性与构建信息

`BUILD_INFO.json` 记录运行时来源及哈希、源码提交和目标 glibc。
`requirements.lock` 和 `wheels/` 保留全部应用依赖版本、哈希与 ARM64 二进制 wheel。
`licenses/` 及 Python 包的 `.dist-info/` 保留第三方许可证。
外部 SHA-256 是传输校验，不是数字签名；应从可信的仓库下载分支获取。

## 兼容验证边界

使用断网、普通用户的 CentOS 7 ARM64 / glibc 2.17 用户空间及 QEMU 验证；
没有在你的虚拟机或真实 CentOS 7 旧内核上运行。安装、依赖检查、TLS、Portal、
授权、ARM shell 任务、CPU/内存/磁盘采集、审计和 MCP 均进行了实际执行检查。
模拟器不支持网卡链路 ioctl，网络原始计数可读，但模拟环境的完整网络采集显示错误。
QEMU 改变 `/proc/PID/cmdline`，因此未将模拟进程伪装成原生进程来通过启停身份校验；
保持生产校验不变，旧内核停止分支另有单元测试。实际宿主机的网卡、Docker socket、
SELinux 和内核行为仍应在首次部署时确认。
