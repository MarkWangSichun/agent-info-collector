# Codex Desktop 采集器（macOS / Windows）

启动时补扫一次本机 `~/.codex/sessions`，之后监听所有项目的 Codex 会话日志。新建、写入或移入 JSONL 文件时，合并 1 秒内的变化，只增量读取受影响的文件。对话中的工具调用等日志写入也会触发采集。空闲时不轮询日志，有待发送或重试的统计事件时仍会通过 HTTPS 上报。旧配置中的 `interval` 已停用。无需修改 Codex 或 Skill。

## 安装和账号管理

需有支持设备配对的 SkillScope 服务端。可使用 [Agent 安装指南](INSTALL.md)，或准备 uv 或 Python 3.13，在固定的仓库目录运行以下命令。

### Windows

使用当前用户的 PowerShell，仓库建议放在 `%LOCALAPPDATA%\agent-info-collector`。首次运行生成配置并暂停，编辑 `config.json` 后重新运行第一条命令。路径可以使用正斜杠，例如 `C:/Users/Alice/skills/example-skill`。

```powershell
# 安装或更新，首次配对后立即启动并检查队列
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\install.ps1
# 查看授权和队列
.\.venv\Scripts\python.exe collect.py --status
# 切换账号或授权失效后重新登录
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\install.ps1 -Login
# 停止并取消登录自启，保留配置、凭证和队列
.\.venv\Scripts\python.exe agent.py remove
```

脚本仅为当前 PowerShell 进程指定执行策略。首次安装在浏览器核对配对码并授权。安装程序通过任务计划程序在当前用户登录后运行 `pythonw.exe`，任务名为 `local.skill-collector-<用户 SID>`。日志和凭证分别位于 `%USERPROFILE%\.codex\skill-collector` 下的 `collector.log` 和 `device.json`。若任务启动失败，查看任务计划程序的上次运行结果和日志。使用原生 Windows 环境，WSL 内的会话目录不在默认采集范围内。

### macOS

```sh
cd agent-info-collector
# 仅首次安装时创建配置
(umask 077 && cp -n config.example.json config.json)
# 编辑 config.json，填写可信服务端的完整 HTTPS 上报地址和要统计的 Skill
bash install.sh
```

示例域名不可用于上报。首次安装时在浏览器核对服务端地址，注册或登录，核对终端配对码并确认授权。脚本会安装当前用户的登录启动项并立即启动。重复安装沿用已有配置和有效授权。

在采集器仓库根目录执行以下命令。

```sh
# 检查授权和当前账号的本地队列
.venv/bin/python collect.py --status

# 切换账号或重新授权，并重启后台任务
bash install.sh --login

# 停止并取消登录自启，保留本地数据和凭证
.venv/bin/python agent.py remove
```

### 授权管理

看板右上角点击用户名可撤销该账号的全部采集器授权。退出网页仅结束浏览器会话。设备授权有效期为 365 天，失效后服务端拒绝上报，待传数据保留。设备凭证保存在仅当前用户可读写的 ~/.codex/skill-collector/device.json。macOS 后台日志位于 ~/Library/Logs/local.skill-collector.log。

## 配置

未配置时，安装脚本会生成 config.json 并暂停，已有文件不会被覆盖。请勿提交本机配置。endpoint 指向指定服务端 的 /api/v1/events，切换服务端需重新授权。账号由设备授权决定，无需填写用户代号。修改配置后重新运行安装脚本。

skills 为名称与目录映射，相对路径以采集器仓库根目录为基准，示例使用 ~/.codex/skills/example-skill。persistent_skills 控制跨轮沿用的名称，省略时仅在配置了一个 Skill 时默认沿用，设为 [] 可关闭。模型与推理强度取自 turn_context，按原值上传 1 至 128 位标识符，允许英文字母、数字和 `_.:+-`。缺失或格式无效时省略对应字段。

## 数据边界

- 从首次启动时间开始。跳过历史轮次和不完整的末行。任务暂按一轮一个，状态区分完成和中断。会话、项目和轮次 ID 用本机随机密钥生成代号。不会上报对话、目录、命令或输出。
- 发送 session.start、tool.completed、skill.loaded、turn.completed 和有证据的 evaluation.result。使用最后一份 turn_token_usage，工具计数只覆盖有结果的 CommandExecution、FileChange、McpToolCall。无法确认会话结束时不发送 session.end。
- **加载和使用分开看**。成功读取配置目录的 SKILL.md 才生成加载事件，每轮每个名称至多一次。支持结构化读取及简单 cat、Get-Content、gc、type。使用轮次还识别 references 下的 Markdown 读取、用户显式启用、上下文中的 skill 注入及客户端 skill_used / skill_loaded 信号。只在本机匹配，上传白名单名称和来源。估算记录不参与已确认的组合或版本比较。
- **沿用范围**。在同一会话、相同工作目录中，已完成轮次的信号可延续至后续轮次，重启后仍保留。可用“启用 $example-skill”“仅本次使用 example-skill”“停用 example-skill”。切换项目清空沿用，缺少工作目录时不推断。既有会话升级后需重新观察到启用信号。提及、查阅文档和同项目无关任务可能误计，完全无可见信号的调用仍可能漏计。
- **自动测试评估**。按一轮一任务，匹配 pytest、dotnet test、Unity / NUnit、Vitest、Jest 的英文控制台摘要。相同工作目录和命令取最后一次结果，不同命令加总，测试范围重叠时可能重复。只写结果文件、输出被截断、未识别的命令可能无评估。失败后观察到成功的 FileChange 并重跑同一命令才记录纠正，未知时省略，无法统计对话中的全部返工。
- **评分边界**。分数为 100 × 通过用例数 /（通过 + 失败），取整。跳过不计入分母。中断、仅跳过或成功摘要与失败退出状态冲突时无定论。任务通过率为通过任务数 /（通过任务数 + 失败任务数）。没有评估、没有明确结论分别列出。结果仅反映观察到的自动测试，无法判定需求验收或美术质量。
- 旧版 state.db 保留且不会自动上传。新版按账号分库，~/.codex/skill-collector/<账号标识>.db 保存匿名密钥、进度和待传事件。断网或限流自动退避重试，成功后删除队列记录。400、409、413、415、422 留在 rejected 队列供排查。更换服务器前先检查待传队列。--once 可在未启动后台服务时执行一次真实采集与发送。

## 测试

在仓库根目录运行，测试使用模拟日志和本地数据，无需连接服务端。

```sh
uv run --no-project --python 3.13 --with-requirements requirements-test.txt python -m pytest -q
```

事件校验使用随仓库发布的 `protocol/v1/event.schema.json`。

开发和提交改动前，请阅读[采集器协作规范](CONTRIBUTING.md)。
