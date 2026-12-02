# Antigravity CLI

本机运行 `agy models` 核对当前账号可用型号。每次委派用完整的带档位后缀型号 ID 锁定档位（已移除 `gemini-4-argon-high` 兜底）。

| 用途 | 型号 ID |
|---|---|
| 评审、复杂架构设计、复杂编程方案、Codex 宿主方案挑刺（`critique`）与双路会诊（`diagnose`） | `gemini-4-neon-xhigh`（Extra High） |
| 日常文案、改写与文案评审 | `gemini-4-hydrogen-high`（High） |

## 推荐调用（经统一 CLI 包装器 `scripts/cli_delegate.py`）

日常委派与需要保留 `session_id` 续接、落盘运行证据、查询模型列表（`models --runner agy --json`）或按工程角色派单时，优先使用 [本机 CLI 统一调度](cli-delegate.md)：

```powershell
# 只读方案 / 文案评审（默认 read，自动锁定 --mode plan）
python "<SKILL_DIR>/scripts/cli_delegate.py" run `
  --runner antigravity --model $model `
  --workspace $projectDir --prompt-file $promptFile --json
```

## 直接调用（底层命令参考）

直接调用本机 PATH 上已登录的 `agy`。Windows 上该命令使用现有的代理配置。文本委派用 `--mode plan`，并在提示中明确只回传建议。PowerShell 示例通过 UTF-8 标准输入传提示，保留中文、引号和多行内容。

```powershell
$agyMessage = @{event = 'user'; message = @{content = $prompt}} | ConvertTo-Json -Compress
$agyArgs = @('--model', $model, '--mode', 'plan', '--input-format', 'stream-json', '--output-format', 'stream-json', '--disable-slash-commands')
$result = & {
    $OutputEncoding = [System.Text.UTF8Encoding]::new($false)
    $agyMessage | & agy @agyArgs | Where-Object { $_ -match '^\{\s*"event"\s*:\s*"result"' } | ConvertFrom-Json
}
$exitCode = $LASTEXITCODE
$result = $result.result
```

需要用文件或截图时按本轮已授权范围提供材料。按 CLI 的 [会话参数](https://antigravity.google/docs/cli/reference/#command-line-flags)及 [AI credits 设置](https://antigravity.google/docs/cli/reference/#configuration-keys-settingsjson)保持本轮使用套餐额度，若当前会话配置允许超额扣费，用本机 `agy --help` 显示的 `--settings` 会话参数覆盖 `useG1Credits: false`。数据格式见 [官方 stdin JSON 流说明](https://antigravity.google/docs/cli/headless/#stream-prompts-from-stdin)。

退出码为 0、终态 `SUCCESS` 且 `response` 有正文才交付。遇到错误时同时看退出码、终态、错误消息和生成是否已结束。保留最终回答与必要的错误摘要，不读取或转发思考过程。

## 额度用尽时

- 文案和文案评审使用 **CLI Hydrogen / High → AI Studio Hydrogen / High**。AI Studio 的目录 ID 为 `gemini-4-hydrogen`。
- 评审、复杂架构与复杂编程使用 **CLI Neon Extra High（`gemini-4-neon-xhigh`）→ AI Studio `gemini-4-neon-xhigh`（Extra High）→ Hark 网页 Claude Opus 5.5**（已移除 Argon 兜底；Neon 额度用尽时也可直接按用户意愿切换 Hark Claude Opus 5.5）。工作流每次切换前先核对当前型号结果与下一个渠道的可用性。
- 只有型号额度用尽或确认该型号不可用时继续尝试。AI Studio 界面明确只接受额外付费时，将该选项视为当前不可用，直接顺延至 Hark 网页 Claude Opus 5.5。登录、验证码、取消、内容拒绝或超时状态不明时走相应恢复流程。切换时只携带本轮所需材料，记录实际使用的渠道和型号。

AI Studio 操作见 [文本型号和 High 回读](aistudio.md#模型选择)。只修改技能时用 `agy models` 和 `agy --model <ID> -p /model` 核对本地配置。
