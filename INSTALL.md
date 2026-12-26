# 通过 Agent 安装 SkillScope 采集器

适用于 macOS 和原生 Windows 上的 Codex Desktop。Windows 请使用 PowerShell，在当前用户下执行。

1. 确认系统和安装目录，具备 Git 和 uv 或 Python 3.13。使用当前用户权限。将仓库保留在固定位置，不要在临时目录启动后台任务。

   Windows 使用以下命令。

   ```powershell
   git clone https://github.com/MarkWangSichun/agent-info-collector.git "$env:LOCALAPPDATA\agent-info-collector"
   Set-Location -LiteralPath "$env:LOCALAPPDATA\agent-info-collector"
   if (!(Test-Path config.json)) { Copy-Item config.example.json config.json }
   ```

   macOS 使用以下命令。

   ```sh
   git clone https://github.com/MarkWangSichun/agent-info-collector.git "$HOME/.local/share/agent-info-collector"
   cd "$HOME/.local/share/agent-info-collector"
   (umask 077 && cp -n config.example.json config.json)
   ```

   首次安装时，请向用户确认可信的 HTTPS 上报地址（路径为 `/api/v1/events`），将其填入本地 `config.json` 的 `endpoint`。按需配置 `skills` 和 `persistent_skills`，不统计 Skill 时分别填写 `{}` 和 `[]`。未确认地址时暂停安装，不要向示例域名发送数据。已有配置请保留，将 JSON 保存为 UTF-8。切换账号、切换服务端或授权失效时，Windows 在安装命令末尾追加 `-Login`，macOS 追加 `--login`。

   Windows 安装命令（仅对本次进程指定执行策略）。

   ```powershell
   powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\install.ps1
   ```

   macOS 安装命令。

   ```sh
   bash install.sh
   ```

   已有安装时在原目录运行脚本。升级前确认仓库来源和工作区状态，使用 `git pull --ff-only`，保留本地配置。

2. 首次安装会打开服务端看板。把终端配对码展示给用户，由用户在浏览器注册或登录，核对配对码后确认授权。不要在聊天或终端索取密码，不读取或展示设备凭证。脚本等待 5 分钟，超时可重试。
3. 确认输出包含 `state = running`、设备授权有效和队列数量。报告安装路径及检查结果。授权有效仅表示设备可上报，产生新轮次后才能验证事件入库。

[切换账号、状态检查与卸载](README.md)
