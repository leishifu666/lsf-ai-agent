# 本机 CLI 统一调度（Codex / Antigravity / OpenCode）

本说明对应融合后的统一 CLI 调度脚本 `scripts/cli_delegate.py`（基于 MIT 协议的 `oil-delegate` 裁剪演进），用于把边界清楚的任务派给本机已安装的 CLI Agent，返回结构化结果、落盘独立运行证据，并支持按 `session_id` 续接原会话与按工程角色路由。

**红线约束**：本脚本**仅调度 `codex`、`antigravity`（`agy`）、`opencode` 三个本机 CLI**，**明确不调用本机 Claude Code CLI**。凡传入 `claude`、`cc`、`claude-code`、`opus`、`hark` 或 `克劳德` 时，脚本会直接拦截并返回退出码 `14`（`REDIRECT_WEB`），指引走 [Hark 网页入口](hark.md)（Claude Opus 5.5）。

记法：`<python>` 指 Python 3.10+（Windows 常用 `python` 或 `py -3`）；`CLI_DELEGATE` 指 `<python> "<SKILL_DIR>/scripts/cli_delegate.py"`。

## 支持的执行器与权限参数

| 正式 Runner 名 | 别名 | 发现命令 | 只读模式（`--mode read`，默认） | 写入模式（`--mode write`） | 会话续接参数 | 模型列表查询 |
|---|---|---|---|---|---|---|
| `codex` | `gpt`, `codex-cli` | `codex` | 新建 `--sandbox read-only`；续接 `-c sandbox_mode="read-only"` | `--dangerously-bypass-approvals-and-sandbox` | `codex exec resume ... <thread_id> -` | 无非交互子命令（按 [Codex CLI](codex-cli.md) 传 `gpt-6.2-sol` / `gpt-6.2-astra` / `gpt-6-luna`） |
| `antigravity` | `agy`, `anti` | `agy` | `--mode plan` | `--dangerously-skip-permissions` | `--conversation <conversation_id>` | `models --runner agy`（调用 `agy models`） |
| `opencode` | `oc` | `opencode` | `--agent plan` + `OPENCODE_PERMISSION` 拒绝 edit/bash/external_directory/question | `OPENCODE_PERMISSION` 放行 edit/bash/external_directory，拒绝 question | `--session <session_id>` | `models --runner opencode`（调用 `opencode models`） |

> - 路径查找顺序：`LSF_AI_AGENT_<RUNNER>_BIN`（兼容 `OIL_DELEGATE_<RUNNER>_BIN`）→ `config.json` 中 `runner_paths` → `PATH` → 已知安装目录。
> - 状态目录默认 `~/.lsf-ai-agent/cli-delegate`（可用 `--home` 或 `LSF_AI_AGENT_DELEGATE_HOME` 覆盖）。
> - 所有调用使用 argv 数组，不经过 shell；沿用各 CLI 自身登录态与 provider，不读取、传递或打印密钥。

## 委托契约（五要素）

派发给本机 CLI 前，提示词应简洁覆盖：

1. **目标与边界**：要查明或修改什么，明确不能改动的范围。
2. **完成标准**：预期行为、边界情况与必须交付的产出。
3. **入口线索**：用 `--file` 提供 1–4 个已核实文件，其余由外部 Agent 自行探索。
4. **真实验证命令**：从仓库配置核实过的具体测试、检查或构建命令，不写空泛的“运行测试”。
5. **最终报告**：改动或结论、涉及文件、验证命令与结果、阻塞或未验证项。

## 常用命令

### 1. 环境扫描与初始化配置

```text
# 只读扫描本机已安装的 CLI（不写配置、不调用模型）
CLI_DELEGATE onboard --scan

# 保存启用池与默认项（按需只启用实际使用的 CLI）
CLI_DELEGATE onboard --enable codex,antigravity,opencode --default-runner ask

# 查看或更新配置（支持 runner[:model][@effort] 与按宿主 @codex/@antigravity 交叉配置）
CLI_DELEGATE config
CLI_DELEGATE config --set-model codex=gpt-6.2-sol --set-effort codex=xhigh
CLI_DELEGATE config --set-model antigravity=gemini-4-neon-xhigh
CLI_DELEGATE config --set-bin opencode=<可执行文件绝对路径>
CLI_DELEGATE config --set-role implement=codex:gpt-6.2-sol@xhigh
CLI_DELEGATE config --set-role review=codex:gpt-6.2-sol@xhigh
CLI_DELEGATE config --set-role critique@codex=antigravity:gemini-4-neon-xhigh
CLI_DELEGATE config --set-role critique@antigravity=codex:gpt-6.2-astra@ultra
CLI_DELEGATE config --set-role critique@default=antigravity:gemini-4-neon-xhigh
CLI_DELEGATE config --set-role diagnose=codex:gpt-6.2-astra@ultra,antigravity:gemini-4-neon-xhigh
```

### 2. 查询真实模型列表

```text
CLI_DELEGATE models --runner antigravity --json
CLI_DELEGATE models --runner opencode --json
```

优先级：`--model` / `--effort`（`flag`） > 角色专属绑定（`role-config`） > `config.json` 中 `runner_models` / `runner_efforts`（`config`） > CLI 自身默认（`cli-default`）。`opencode` 的 `--model` 需带 `provider/model` 前缀，`--effort` 会透传为 `--variant`。

### 3. 派发新任务与续接会话

```text
# 只读分析/复杂架构/3D 方案（默认 read；Astra 使用 ultra 档）
CLI_DELEGATE run --runner codex --model gpt-6.2-astra --effort ultra \
  --workspace "<项目绝对路径>" --file "<入口文件>" \
  --prompt "<委托契约>" --json

# 长中文提示词建议写入 UTF-8 文件后用 --prompt-file 传入（避免 Windows 命令行长度/转义问题）
CLI_DELEGATE run --runner antigravity --model gemini-4-neon-xhigh \
  --workspace "<项目绝对路径>" --prompt-file "<提示文件路径>" --json

# 用户明确授权外部 CLI 直接改代码时，显式传 --mode write 或走 --role implement
CLI_DELEGATE run --runner codex --model gpt-6.2-sol --effort xhigh --mode write \
  --workspace "<项目绝对路径>" --prompt-file "<契约文件>" --json

# 仅 codex 支持 --image（附参考图）与 --search（开启实时联网）
CLI_DELEGATE run --runner codex --model gpt-6.2-sol --effort xhigh \
  --image "<图片路径>" --search --workspace "<项目绝对路径>" --prompt "<提示>" --json

# 同一 runner 续接原会话（只传本轮新增发现或返工要求）
CLI_DELEGATE run --runner codex --mode write --session "<session_id>" \
  --workspace "<原工作区>" --prompt "<本轮返工清单>" --json

# 启动前核对组装命令（不执行外部 CLI）
CLI_DELEGATE run --runner opencode --workspace "<项目绝对路径>" --prompt "<测试>" --dry-run --json
```

### 4. 按工程角色委派（衔接 `oil-plan` / `oil-code-review` / `oil-bug-fix`）

| 角色 | 用途 | 锁定模式 | 槽位数 | 当前默认分工 |
|---|---|---|---|---|
| `implement` | 按已确认方案落地实现（主力执行手） | `write` | 1 | `codex:gpt-6.2-sol@xhigh`（听从架构/评审模型指挥干活） |
| `critique` | 动手前方案挑刺（按当前宿主交叉） | `read` | 1 | `--host codex` → `antigravity:gemini-4-neon-xhigh`；`--host antigravity` → `codex:gpt-6.2-astra@ultra` |
| `review` | 写完后独立代码审查 | `read` | 1 | `codex:gpt-6.2-sol@xhigh`（全新只读独立会话） |
| `diagnose` | 疑难缺陷双路独立会诊 | `read` | 2（`--role-slot 1` 与 `2`） | 槽位 1：`codex:gpt-6.2-astra@ultra`；槽位 2：`antigravity:gemini-4-neon-xhigh` |

调用方式：

```text
CLI_DELEGATE run --role critique --host codex --workspace "<项目绝对路径>" --prompt-file "<方案文件>" --json
CLI_DELEGATE run --role critique --host antigravity --workspace "<项目绝对路径>" --prompt-file "<方案文件>" --json
CLI_DELEGATE run --role implement --workspace "<项目绝对路径>" --prompt-file "<契约文件>" --json
CLI_DELEGATE run --role review --workspace "<项目绝对路径>" --prompt-file "<审查提示>" --json
CLI_DELEGATE run --role diagnose --role-slot 1 --workspace "<项目绝对路径>" --prompt-file "<会诊简报>" --json
CLI_DELEGATE run --role diagnose --role-slot 2 --workspace "<项目绝对路径>" --prompt-file "<会诊简报>" --json
```

> 宿主识别顺序：命令行 `--host` > 环境变量 `LSF_AI_AGENT_HOST` > 自动检测 Codex / Antigravity 宿主环境变量 > `default` 分支。建议调用 `critique` 时显式传入 `--host codex` 或 `--host antigravity`。

状态码与处理约定：

- **`NEEDS_ROLE_CHOICE`（退出码 `12`）**：该角色尚未保存偏好。把 `candidates`（含 `host`、`hark` 与可用本机 CLI）展示给用户问一次；用户同意长期记住时用 `config --set-role <role>=<choice>` 保存，仅用本次则改传 `--runner` 或直接走对应通道。
- **`USE_HOST`（退出码 `13`）**：该角色配置由当前宿主自己承担。改用当前宿主的全新子 Agent（遵循对应只读/写入权限），不调外部 CLI。
- **`USE_HARK` / `REDIRECT_WEB`（退出码 `14`）**：该角色配置为 `hark` 或调用方误传了 `claude/cc/opus`。停止 CLI 调用，转按 [Hark 网页入口](hark.md)（`https://hark.com/projects/new`，默认 Claude Opus 5.5）执行。
- 若 `review` / `critique` 与 `implement` 配置为同一个外部目标，`config` 会返回 `warnings`，提示用户改选不同模型以保证独立视角。

## 运行产物与验收

每次真实运行在 `~/.lsf-ai-agent/cli-delegate/runs/<timestamp>-<id>/` 下保存：

- `prompt.txt`：实际发出的完整提示词
- `output.md`：精简 Markdown 摘要（优先读取）
- `result.json`：退出码、`session_id`、`resume_command`、耗时、错误与路径元数据
- `events.jsonl` / `stderr.log`：原始输出与错误日志（仅排错时读取）

回收后必须由主会话完成验收：

1. 检查工作区实际改动是否越出契约边界；
2. 检查现有测试是否被删除、跳过或弱化；
3. 主会话亲自重跑契约指定的局部验证命令；外部 Agent 自报“测试通过”不能替代本地核验。
4. 非零退出、协议错误或超时后不盲目重试，先排查登录、权限、额度或任务范围再决定续接或新开任务。
