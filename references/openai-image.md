# OpenAI / Codex 生图 API（临时默认渠道）

使用 OpenAI Platform API 额度作为 `lsf-ai-agent` 的**临时默认生图与改图渠道**。保留 AI Studio 与 Google Flow（`Nano Banana 2.1`）作为显式可选渠道；想切回网页渠道时，将 `scripts/browser_policy.mjs` 的 `DEFAULT_IMAGE_PROVIDER` 改回 `'aistudio'` 即可恢复。

## 依赖、接口与凭据

- Python 3.10+，HTTP 使用标准库，像素与 Alpha 验收依赖 Pillow。
- 接口固定为 `https://api.openai.com/v1`，仅允许 `/models`、`/images/generations` 和 `/images/edits`；阻止 HTTP 重定向，保留 TLS 证书验证；从不把 `Authorization` 发往第三方或图片下载 URL。
- 代理优先沿用进程环境变量（`HTTP_PROXY` / `HTTPS_PROXY` / `ALL_PROXY`），未设置时读取已启用的 Windows 系统代理，不修改系统设置。
- 密钥读取顺序：当前进程 `OPENAI_API_KEY` → Windows 凭据管理器 `LSF-AI-Agent:OpenAI`。使用者需自行配置凭据；不在仓库、配置或命令参数中存明文密钥。

常用管理与自检命令（均不产生生图费用）：

```powershell
# 1. 隐藏输入 OpenAI API Key，写入或轮换当前用户的 Windows 凭据管理器
python -B -X utf8 scripts/openai_image.py auth --set

# 2. 检查凭据状态与默认参数表（纯本地）
python -B -X utf8 scripts/openai_image.py defaults

# 3. 核对代理、凭据与 /v1/models 可见性（不产生生图费用）
python -B -X utf8 scripts/openai_image.py doctor

# 4. 查看或校准本地额度账本（美元，默认初始 $100）
python -B -X utf8 scripts/openai_image.py budget --status
python -B -X utf8 scripts/openai_image.py budget --set 100
```

也可在 `credential_store.py` 侧操作：`python -B -X utf8 scripts/credential_store.py --provider openai --set`。

## 默认参数与模型选型

| 参数 | 默认值 | 可选项与说明 |
|---|---|---|
| `--model` | **`gpt-image-2.6-flare`** | **仅限 GPT Image 2.6 系列**：默认快速模型 `gpt-image-2.6-flare`；高精度细节/多轮一致性可选 `gpt-image-2.6-sunburst`，拒绝 2.5 及其他旧型号 |
| `--resolution` | **`2K`** | `1K`、`2K`（默认）、`4K`；超过 `2560×1440` 的高分辨在官方标为实验性，返回 JSON 会标 `experimental_resolution: true` |
| `--aspect-ratio` | **`1:1`** | `1:1`、`16:9`、`9:16`、`4:3`、`3:4`、`3:2`、`2:3`、`5:4`、`4:5`、`21:9`；按任务画面用途显式传入 |
| `--size` | 未指定 | 显式 `WIDTHxHEIGHT` 或 `auto`，指定时覆盖 `--resolution` 和 `--aspect-ratio`。宽高须为 16 的倍数、单边 `≤3840`、总像素 `655,360～8,294,400`、比例 `1:3～3:1` |
| `--scene` | **`normal`** | **一般画面默认 `normal`（`quality=high`、`complexity=high`）**；**简单画面选 `simple`（`quality=medium`、`complexity=medium`）**，适用于单主体白底、扁平图标、简单草图或局部换底 |
| `--quality` | 随 `--scene` | 显式覆盖渲染质量：`auto`、`low`、`medium`、`high`、`xhigh`、`max` |
| `--complexity` | 随 `--scene` | 显式覆盖 GPT Image 2.6 构图规划复杂度：`low`、`medium`、`high`（官方不另计费） |
| `--output-format` | **`png`** | `png`、`jpeg`、`webp`、`gif`、`svg`（`gif` / `svg` 须 `n=1`） |
| `--output-compression` | 未指定 | `0～100`，仅 `jpeg` / `webp` 可用 |
| `--background` | **`auto`** | `auto`、`opaque`、`transparent`（透明背景要求 `png` 或 `webp`） |
| `--moderation` | **`auto`** | `auto`、`low` |
| `--n` | **`1`** | `1～10`；`gif` / `svg` 固定为 `1` |
| `--output-dir` | 当前目录 | 默认当前工作目录（可通过环境变量 `LSF_IMAGE_OUTPUT_DIR` 配置）；也可用 `--output <文件路径>` 指定确切文件名（默认不覆盖已有文件，需覆盖加 `--overwrite`） |

### 2K 默认尺寸映射表

所有预设均已校验满足 OpenAI `16` 像素倍数与比例/像素边界约束：

| 比例 | 1K | 2K（默认） | 4K（实验性） |
|---|---|---|---|
| `1:1` | `1024x1024` | **`2048x2048`** | `2880x2880` |
| `16:9` | `1344x768` | **`2048x1152`** | `3840x2160` |
| `9:16` | `768x1344` | **`1152x2048`** | `2160x3840` |
| `4:3` | `1152x864` | **`2048x1536`** | `3264x2448` |
| `3:4` | `864x1152` | **`1536x2048`** | `2448x3264` |
| `3:2` | `1536x1024` | **`2064x1376`** | `3504x2336` |
| `2:3` | `1024x1536` | **`1376x2064`** | `2336x3504` |
| `5:4` | `1120x896` | **`2080x1664`** | `3200x2560` |
| `4:5` | `896x1120` | **`1664x2080`** | `2560x3200` |
| `21:9` | `1680x720` | **`2352x1008`** | `3696x1584` |

## 常用调用示例

```powershell
# 一般画面（默认）：gpt-image-2.6-flare + 2K (2048x1152) + quality=high + complexity=high
python -B -X utf8 scripts/openai_image.py generate `
  --aspect-ratio 16:9 `
  --prompt "极简现代建筑中庭，自然晨光，干净材质层次"

# 简单画面（单主体/图标/简洁构图）：--scene simple 自动切到 quality=medium + complexity=medium
python -B -X utf8 scripts/openai_image.py generate `
  --aspect-ratio 1:1 --scene simple `
  --prompt "浅灰背景上的极简陶瓷杯单品，柔和自然光"

# 带参考图编辑（自动切换 /v1/images/edits，支持重复 --image 最多 16 张，可选 --mask）
python -B -X utf8 scripts/openai_image.py generate `
  --image './product.png' `
  --aspect-ratio 3:4 `
  --model gpt-image-2.6-sunburst `
  --prompt "保持主体外形与文字不变，将背景换成浅灰微水泥桌面与柔和侧光"
```

多行中文或含特殊符号的提示词，推荐写入临时 UTF-8 文件后用 `--prompt-file` 或管道 stdin 传入，避免终端转义问题。

## 强制费用与余额底部播报

**每次完成 `openai_image.py generate` 调用后，必须在回复消息最底部明确告知用户本次扣费与账户剩余余额**，可直接引用脚本返回的 `billing.footer`：

- **本次估算扣费**：按 OpenAI 公布单价（文本输入 \$5/1M、缓存文本 \$1.25/1M、图片输入 \$8/1M、缓存图片 \$2/1M、图片输出 \$30/1M）× API 实际返回的 `usage` token 数计算。2K 方形（`2048×2048`）单张输出参考约 `medium` \$0.088、`high` \$0.107。
- **账户余额追踪与口径**：OpenAI 官方**不对 `sk-proj` 项目 Key 提供实时账户余额查询 API**（`GET /v1/organization/costs` 仅支持组织 Admin Key 且只返回历史消费，不返回剩余额度）。因此脚本在 `%LOCALAPPDATA%\lsf-ai-agent\openai_image_ledger.json` 维护本地 \$100.00 账本，每次出图自动扣减并在 `billing.remaining_estimated_usd` 与 `billing.footer` 输出估算余额。播报时必须保留“本地估算余额，以 `platform.openai.com` 账单为准”说明，若与其他工具共用额度可随时运行 `openai_image.py budget --set <当前实际余额>` 校准。

## 计费保护、校验与边界

- **禁止自动重试付费请求**：超时、网络中断、HTTP 429/5xx 均只返回一次结果，不会自动重发扣费；429 带 `Retry-After` 时在 JSON 中回传 `retry_after_seconds`。
- **保存后实际像素验收**：脚本落盘后立即用 Pillow 读取真实宽高、格式、Alpha 范围和透明像素数，回传 `all_sizes_matched` 与 `images[].size_matched`。
- **编辑说明**：按官方 `gpt-image-2.6` 建议，`/v1/images/edits` 请求默认不发送 `input_fidelity`。
- **验证边界**：离线单元测试覆盖默认参数、尺寸约束、费用计算与本地账本、代理配置、不转发 Authorization 到下载 URL、密钥防泄漏及无自动重试；不代表实际账号余额或真实联网出图。使用前请先配置环境变量或 Windows 凭据管理器并运行 `doctor` 自检。

## 官方依据

- [OpenAI 图片生成指南](https://developers.openai.com/api/docs/guides/image-generation)
- [OpenAI Images API 参考（Generations / Edits）](https://developers.openai.com/api/reference/resources/images/methods/edit)
- [OpenAI 账单余额查看入口](https://platform.openai.com/settings/organization/billing/overview)
