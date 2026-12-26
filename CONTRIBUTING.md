# SkillScope 采集器协作规范

一次改动聚焦一个问题。先说明什么输入会触发问题、当前结果和预期结果。修复缺陷时，先用模拟数据复现，再保留对应的回归用例。

## 本地验证

在采集器仓库根目录运行以下命令。测试使用临时目录、模拟日志和模拟 HTTP 响应，无需配置账号或启动后台任务。

```sh
uv run --no-project --python 3.13 --with-requirements requirements-test.txt python -m pytest -q
```

在 [test_collect.py](test_collect.py) 中复用 `log`、`turn()` 和 `command()` 构造输入。用 `tmp_path` 隔离数据库，用 `httpx.MockTransport` 模拟服务端。按改动选择回归场景。

| 改动位置 | 重点验证 |
| --- | --- |
| `parse_events.py` | 区分 Skill 加载和使用，验证切换目录、停用和重启后的沿用范围 |
| `quality.py` | 同一命令重跑取最后一次结果，跳过、中断或证据不足时避免误判通过 |
| `collect.py` | 末行补全后只采集一次，重启不重复入队，区分发送成功、暂时失败和明确拒收 |
| `account.py` | 授权失效时保留待传事件，切换账号后隔离队列 |
| `agent.py`、`install.sh`、`install.ps1` | 验证重复安装保留配置、启动和移除行为，注明实际验证的平台 |

手动验证时注意，`bash install.sh` 会安装并启动登录任务，`collect.py --once` 会读取真实会话并尝试上报。需要验证这些行为时，使用隔离的测试环境和测试账号。

## 隐私与协议

- 只提交虚构数据。配置、设备凭证、本地数据库和真实会话日志不得进入提交、截图或 PR。
- 修改采集字段时，在模拟对话、路径、命令和输出中放入可识别的测试字符串，断言序列化后的事件不含这些内容。会话、项目和轮次标识只上报本机生成的代号。
- 对照[数据边界](README.md#数据边界)和[事件 Schema](protocol/v1/event.schema.json)检查字段。协议变更需与服务端核对版本和兼容性，同步更新随仓库发布的 Schema、测试和相关文档。

## 提交与 Pull Request

采用 [Conventional Commits](https://www.conventionalcommits.org/zh-hans/v1.0.0/)，类型用小写英文，建议使用 `collector` 作为范围。标题和正文用中文，正文说明原因、改动和实际验证结果。

PR 中附上最小复现输入、修改前后的结果和未验证项。涉及上报字段、设备授权或数据库结构时，说明对隐私、已有配置和待传事件的影响。不兼容变更在提交标题中用 `!` 标记或添加 `BREAKING CHANGE:` 脚注，并提供迁移步骤。
