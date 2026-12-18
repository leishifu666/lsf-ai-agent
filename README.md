# LSF-AI 调度 Skill

<p align="center">
  <img src="./assets/lsf-ai-agent-cover.webp" alt="AI Agent Orchestration — 多个 AI 分工协作、相互审阅，最后回到原项目验证结果" width="540">
</p>

平时写项目，我会把活分给趁手的模型。重构前先让 Gemini 4 Neon 过一遍方案，写前端和改 bug 找 DeepSeek，做代码视频或强动效就去 Hark 找 Claude Opus 5.5。这个技能把这些用法记下来，省得每次都手动换渠道、再解释一遍项目。

把这个技能装到支持 [SKILL.md](SKILL.md) 的编程助手里，直接说要做什么。助手会整理本轮用得上的材料，发给对应的模型，再把结果带回原项目验证。

## 平时怎么分工

| 任务 | 渠道 | 模型与设置 |
|---|---|---|
| 文案、文档与评审 | Antigravity CLI（默认）<br>Hark（点名 Claude） | Gemini 4 Hydrogen / High，额度用完切 AI Studio Hydrogen / High<br>Claude Opus 5.5 |
| 日常改代码、编码落地与修复（主力执行手） | Codex CLI（主力执行手）<br>DeepSeek（网页可选）<br>OpenCode CLI（显式指定） | `gpt-6.3-astra` / `max`（性价比优先），平时听从其他架构/评审模型指挥去改代码干活，也承担独立代码审查（`review`）<br>DeepSeek 须同时开启深度思考和智能搜索<br>OpenCode 按 `--model <provider/model>` 经 `scripts/cli_delegate.py` 调用 |
| 评审、复杂架构设计与复杂编程方案 | Antigravity CLI | `gemini-4-neon-xhigh`（Extra High），已移除 Argon 兜底，[额度用尽时顺延切 AI Studio `gemini-4-neon-xhigh` → Hark Claude Opus 5.5](references/antigravity.md#额度用尽时) |
| 复杂架构设计、技术方案权衡和 3D 建模方案 | Codex CLI（点名 GPT） | `gpt-6.3-astra` / `ultra` |
| 批量抽取字段、分类和固定格式整理 | Codex CLI（默认） | `gpt-6-luna` / `low` |
| 工程角色委派（审查 / 挑刺 / 双路会诊 / 契约实现） | `scripts/cli_delegate.py --role` | `implement`=`gpt-6.3-astra@max`；`review`=`gpt-6.3-astra@max`（只读独立会话）；`critique`=按当前宿主交叉（Codex→`gemini-4-neon-xhigh`，Antigravity→`gpt-6.3-astra@ultra`）；`diagnose`=`gpt-6.3-astra@ultra` + `gemini-4-neon-xhigh`，详见 [本机 CLI 统一调度](references/cli-delegate.md) |
| 代码视频和强动效 | Hark | Claude Opus 5.5，[新项目优先，普通聊天兜底](references/hark.md) |
| 前端审美与视觉设计 | AI Studio 或 Hark | Gemini 3.1 Pro / High 或 Claude Opus 5.5 |
| 生图和图片编辑 | OpenAI / Codex API（临时默认）<br>AI Studio（可选）<br>Google Flow（可选） | OpenAI API：`scripts/openai_image.py`，默认快速模型 `gpt-image-2.6-flare`、2K、`high` 质量，高精度可选 `gpt-image-2.6-sunburst`，[使用说明](references/openai-image.md)<br>AI Studio：**Nano Banana 3**（`gemini-nano-banana-3`），支持 2K / 4K / 8K、14 种比例，以及原生透明底（RGBA Alpha）、图层拆解与对象分割编辑<br>Flow：同型号，每次出 2–4 张、5 种常用比例与 2K / 4K 高清重塑下载，[使用说明](references/flow.md) |
| 指定的设计或综合分析 | Kimi 或智谱 | Kimi K3 或 GLM-5.3，均用极致档 |

**凡点名 Claude、克劳德、Opus 或 Hark（无论设计、代码、会诊还是文案）一律走 Hark 网页，不调用本机 Claude Code CLI。** 同一任务改稿沿用原项目。详见 [本机 CLI 统一调度](references/cli-delegate.md) 与 [Codex CLI 调用方式](references/codex-cli.md)。

### 生图三渠道：OpenAI / Codex API（临时默认）、AI Studio 与 Google Flow

- **OpenAI / Codex Image API（临时默认）**：通过 `scripts/openai_image.py` 直接调用官方 `https://api.openai.com/v1`，默认快速模型 **`gpt-image-2.6-flare`**、默认 **2K**（支持 10 种预设比例与自定义 16 倍数像素）、一般画面默认 `high`（`quality=high`、`complexity=high`），简单画面加 `--scene simple` 切为 `medium`，默认 `output_format=png`，带 `--image` 自动走编辑接口。每次生成自动按真实 `usage` 计算费用并更新本地 `$100` 账本，输出底部费用与估算余额播报。高精度任务可切 `gpt-image-2.6-sunburst`。详情见 [OpenAI 生图 API 说明](references/openai-image.md)。
- **AI Studio（点名切回或显式指定）**：精确锁定 **`gemini-nano-banana-3`（Nano Banana 3）**，支持 **2K / 4K / 8K** 分辨率、**14 种比例**（含 `21:9`、`2:3`、`4:5` 等）与 `High` 思考强度，并具备**原生 Alpha 透明底输出、单次图层拆解（含背景补全）、精细对象分割与空间控制**能力。
- **Google Flow（点名或提供项目链接时启用）**：适合一次批量生成 **2–4 张**图对比选稿（默认 2 张），每次生成主动选定并回读 `Nano Banana 3`，支持 `16:9`、`4:3`、`1:1`、`3:4`、`9:16` 五种常用比例；生成完成后可按 **1K 原始尺寸** 或 **2K / 4K 高清重塑** 下载（可用规格取决于当前账号权限）。三个渠道相互独立，不因单次失败自动互换。详情见 [Flow 生图说明](references/flow.md)。

## 环境准备

先装好默认浏览器流程需要的 Ego Lite 和 `ego-browser`。其他工具按用途准备。

| 安装要求 | 工具或账号 | 什么时候需要 | 官方入口 |
|---|---|---|---|
| **必装** | Ego Lite | 让助手操作 AI Studio、Google Flow、Hark 等网页 | [下载 Ego Lite](https://lite.ego.app/download) · [Windows 安装指南](https://lite.ego.app/document/en/docs/windows/quick-start) |
| **必装** | `ego-browser` 技能 | 随 Ego Lite 首次设置安装。完成后重开助手，确认能选到 `ego-browser` | [启用浏览器技能](https://lite.ego.app/document/en/docs/skills#load-the-browser-skill) |
| **推荐选装** | Antigravity CLI（`agy`） | 账号支持推荐模型时，优先用 CLI 做文案、评审和复杂编程。装好后运行 `agy` 登录 | [CLI 官方安装步骤](https://antigravity.google/docs/getting-started?tab=cli#download-and-install) |
| 按需安装 | Codex CLI（`codex`） | 选择 GPT 渠道或使用 Luna 整理数据时需要。安装后运行 `codex login`，用 `codex login status` 核对登录 | [Codex CLI 官方文档](https://learn.chatgpt.com/docs/codex/cli) |
| 按需账号 | Google AI Pro / Ultra | 使用推荐的 CLI Gemini 4 模型时，个人账号建议用正式付费的 Pro 或 Ultra。用 `agy models` 确认可用型号 | [Google AI 会员方案](https://one.google.com/about/google-ai-plans/) · [CLI 模型权限](https://antigravity.google/docs/models) |
| 按需安装 | Git | 用下方的 `git clone` 安装技能时需要 | [下载 Git](https://git-scm.com/downloads/) |
| 按需安装 | Node.js 18+ | 运行本地 JavaScript 脚本或测试，脚本只用 Node.js 内置模块 | [下载 Node.js](https://nodejs.org/en/download) |
| 按需安装 | Python 3.10+ | 使用可选的贞贞 API 或运行 Python 测试 | [下载 Python](https://www.python.org/downloads/) |

没有 Pro / Ultra 的个人账号可以先跳过 CLI，按任务直接指定 [AI Studio](https://aistudio.google.com/prompts/new_chat) 或 [Hark](https://hark.com/projects/new)，需要时在网页里登录。

## 安装与使用

想一次装齐，可以把这句话发给编程助手。

```text
帮我从 https://github.com/leishifu666/lsf-ai-agent 安装这个技能，再按 README 的官方下载链接一次装齐 Git、Ego Lite、ego-browser、Antigravity CLI、Node.js 和 Python。已装的跳过，需要登录时叫我。
```

把仓库克隆到助手的技能目录，保留仓库内的文件结构。

```powershell
git clone https://github.com/leishifu666/lsf-ai-agent.git "$HOME/.agents/skills/lsf-ai-agent"
```

Codex 也可以放在 `$HOME/.codex/skills/lsf-ai-agent`。本地如果已经改过旧版本，先克隆到别的目录对比，别直接覆盖。装好后刷新技能或新开对话，就可以这样用。

```text
使用 $lsf-ai-agent，让 Gemini 4 Neon 给出当前项目的重构方案。
使用 $lsf-ai-agent，让 Codex CLI 用 Astra Max 排查这次回归，用 Astra Ultra 给出复杂架构方案。
使用 $lsf-ai-agent，这次我复制粘贴中转，请给我一份完整的 Gemini 交接提示。
使用 $lsf-ai-agent，用默认 OpenAI API（gpt-image-2.6-flare）生成 16:9、2K 的图片。
使用 $lsf-ai-agent，在 AI Studio 生成 16:9、2K 的图片。
使用 $lsf-ai-agent，用 Flow 生成 4 张 3:4 竖版产品图，按 2K 高清重塑下载。
```

### OpenAI / Codex 生图 API（临时默认）

使用 OpenAI Platform 的 `$100` API 额度，默认走快速模型 `gpt-image-2.6-flare` 与 2K 分辨率。Windows 下先运行以下命令隐藏录入密钥（也可通过环境变量 `OPENAI_API_KEY` 提供）：

```powershell
python -B -X utf8 scripts/openai_image.py auth --set
python -B -X utf8 scripts/openai_image.py defaults
python -B -X utf8 scripts/openai_image.py doctor
```

详情看 [OpenAI 生图 API 说明](references/openai-image.md)。

### 贞贞 API（可选）

只在你明确要求走贞贞 API 时启用。需自备账号和密钥。Windows 可以在仓库根目录运行以下命令，输入时密钥会隐藏。

```powershell
python -B -X utf8 scripts/credential_store.py --set
python -B -X utf8 scripts/credential_store.py --status
```

其他系统在当前进程里设置 `T8STAR_API_KEY` 环境变量，仓库里不存密钥。详情看 [API 契约](references/runtime.md)。

## 本地验证

改了脚本或路由，可以在仓库根目录跑离线检查。

```powershell
node --test scripts/tests/browser_policy.test.mjs scripts/tests/gemini_browser.test.mjs
python -B -X utf8 -m unittest discover -s scripts/tests -v
python -B -X utf8 scripts/cli_delegate.py onboard --scan
python -B -X utf8 scripts/openai_image.py defaults
python -B -X utf8 scripts/gemini_agent.py route --task design
```

## 许可证

[MIT](LICENSE)。外部网站、浏览器工具和模型服务各自遵循它们自己的使用条款。其中 `scripts/cli_delegate.py` 的本机 CLI 包装与角色委派机制基于 MIT 协议的 [`oil-oil/oil-delegate`](https://github.com/oil-oil/oil-dev-skills)（Copyright (c) 2026 oil-oil）裁剪融合。
