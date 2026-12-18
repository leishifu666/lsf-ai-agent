# Google AI Studio

入口为 <https://aistudio.google.com/prompts/new_chat>。2026-11-19 在 Ego Lite 的用户登录态核对了文本型号和 High 回读，未发送生成请求。早期生图和搜索验证见下文。

## 模型选择

先点 `button.model-selector-card`，搜索框 `input[placeholder="Search for a model or agent"]`，填精确 ID，选择对应目录项，再回读模型标签。

| 用途 | 目录 ID | 当次验证 |
|---|---|---|
| 前端审美、视觉方向与设计审查 | `gemini-3.1-pro-preview` | 型号与 High 回读成功 |
| CLI Hydrogen 额度用尽后的文案、改写和文案评审 | `gemini-4-hydrogen` | 型号与 High 回读成功；中文可见 `双子座4号氢` |
| CLI Neon Extra High 额度用尽后的评审、复杂架构与编程兜底 | `gemini-4-neon-xhigh`（再不可用时顺延 Hark Claude Opus 5.5，已移除 Argon） | 用户指定兜底型号，首次切入按界面实际目录项与思考档位回读核验 |
| 生图 | `gemini-nano-banana-3` | 2026-12-09 实测 `2K / 3:4 / High` 成功（1752×2336）；分辨率下拉含 `Auto / 1K / 2K / 4K / 8K` |

文本入口使用 `createAIStudioBrowser(page, {task}).configureText({model})`，按精确目录项切换并核对型号与 High。界面翻译可能在选择后更新，提交前再次核对当前值。看到付费专用提示时按型号不可用处理，继续已有额度兜底。

## 右侧面板与思考

`loc=role:combobox[name="Thinking Level"]` 展开，读取当前可见 `mat-option`，同轮选择并等待最终组合框回读。

- Pro：Low / Medium / High；选 **High**。
- Gemini 4 Hydrogen 选 **High**；Gemini 4 Neon（`gemini-4-neon-xhigh`）选 **Extra High**（已移除 Argon 兜底）。
- Nano Banana 3：Minimal / Medium / High；默认 **High**。
- 中文自动翻译可能显示“高的/中等的/低的”，型号以确切目录 ID 或已核对的界面标签识别。High 选择后曾短暂出现空标签，辅助脚本等待回读。

工具是实际 `button[role="switch"]`，以 `aria-label` 定位、`aria-checked` 回读：

| 工具标签 | 用法 / 验证范围 |
|---|---|
| `Grounding with Google Search` | 需要当前资料时打开，最终核对来源引用。Pro 曾遇到内部错误，本次只核对模型与 High |
| `Grounding with Google Maps` | 按地点任务需要检查；仅观察到开关，未跑实测 |
| `Browse the url context` | URL 材料按任务需要检查；未跑实测 |
| `Code execution` / `Structured outputs` / `Function calling` | 本次只检查可见性，未跑对应任务，不默认启用 |
| `Image search` | Nano Banana 3 上可见；普通生图保持关闭，未验证检索效果 |

切模型后重新检查可用工具。搜索以本轮实际检索与来源引用为准。

## Nano Banana 3 图片设置

用 `createAIStudioBrowser(page,{task:"image"})`；`configureImage({resolution:"2K",aspectRatio:"16:9",thinking:"High"})` 会先验证硬约束再操作页面。

| 右侧组合框 | 允许选择 |
|---|---|
| `Resolution` | **2K / 4K / 8K**（默认主力 2K），禁止 1K 与 Auto |
| `Aspect ratio` | 已观察到 1:1、9:16、16:9、3:4、4:3、3:2、2:3、5:4、4:5、21:9、4:1、1:4、8:1、1:8；按任务选明确值，不用 Auto |
| `Thinking Level` | 默认 High |

只允许 `gemini-nano-banana-3`，拒绝 Nano Banana 2.1、Nano Banana Pro 与 2 Lite。原图尺寸会随比例变化，不应把 2K 简化为固定 2048 边长。

2026-12-09 实测：`gemini-nano-banana-3` + `2K / 3:4 / High` 最终原图 **1752×2336**（JPEG，约 33.24 秒），文字拼写与光影材质完整；4K 与 8K 下拉项已核对可见但尚未单独跑生图实测。初期如出现低清预览图，不得提前交付。

## Nano Banana 3 核心能力与使用建议

依据 Google 官方模型目录说明与 2026-12 发布资料（注：AI Studio 网页端、Flow 与 Gemini API 控件开放进度存在差异，具体导出格式以当次界面控件及保存后的真实文件头核验为准）：

1. **原生 Alpha 透明底（RGBA PNG）**：支持直接生成带真实透明通道的独立主体素材（产品抠图、图标、贴纸、UI 元件，及玻璃反光/柔和阴影等半透明边缘），无需再用绿幕或纯白底二次抠图。提示词建议明确写清透明要求（例如 `isolated cleanly on a transparent RGBA background, native alpha transparency`）；保存后**必须核验真实文件格式为 PNG 且包含有效 Alpha 通道**，不能仅凭界面棋盘格宣称已透明。
2. **单次图层拆解（Layer Decomposition）**：可将一张平面位图拆分为 3–6 层全画布可复用透明图层（如背景、前景主体、装饰图形、文字层），并自动补全被剥离元素后方被遮挡的隐藏背景像素，方便直接导入 Figma / Photoshop 二次排版。
3. **精细对象分割与局部编辑（Object Segmentation & Spatial Control）**：支持通过文字提示、点选、涂鸦或框选锁定单个对象的精确像素边界，仅修改目标物体颜色（支持 HEX 色号）、材质或空间位置，并自动重算环境光影与遮挡，其余静态背景保持不变。
4. **分层可编辑 SVG 输出（Layered SVG with Live Text）**：在支持的接口与流程（如 Gemini API `svg-layering` 或 Flow）中，可输出包含真实可编辑 `<text>` 与结构化 `<g>` 分组的矢量 SVG 文件（AI Studio 网页端是否直接提供 SVG 导出以当次可见控件为准）。
5. **最高 8K 空间放大**：在 1K/2K 基础生成之上支持无损风格一致放大至 4K / 8K。**推荐工作流**：复杂构图、多轮精修或透明底边缘微调任务，先用 **2K** 完成构图定稿与编辑，最后再切 **4K / 8K** 放大导出，避免过早放大导致边缘伪影或发丝/烟雾半透明杂边固化。

## 提交、完成、保存

- 输入 `textarea[aria-label="Enter a prompt"]`；原生输入后比较全文。Run 按钮可见文本为 `Run keyboard_return`，生成中为 Stop。不要反复点击。
- 最终内容范围：`ms-chat-turn:not(.thought-activity-host) .chat-turn-container.model`，文本根为 `ms-cmark-node.cmark-node`。思考活动在独立 thought turn 中，必须排除。
- 记录提交前最终回答数量和 `ms-chat-turn` 的 id；优先比较回答 id，虚拟列表的数量不能单独证明新旧。等待新回答的非空正文/最终图片、`.turn-footer` 完成区、Stop 消失和 Run 可用。Run 提前恢复时正文曾尚未渲染，不可提前宣布完成。内部错误也有回答容器，不算成功。辅助模块的 `send()` 返回提交身份，`waitForResult(submission)` 执行上述检查。
- 本轮出现明确的额度错误时，脚本返回 `AISTUDIO_QUOTA`，结合界面可见状态核对后按任务路由切换。普通内部错误、生成超时与内容拒绝按各自原因处理。
- 生图读取本轮最后完成的 `img.loaded-image`，检查 `naturalWidth/naturalHeight/complete`；排除 Thinking 的小图标。预览与最终图片可能同时存在，取最终完整尺寸。
- 悬停最终图片出现 `button[aria-label="Download"]` 或 `View full image`。当次 UI 下载事件曾超时，不把点击下载称为已保存。
- 下载未落盘时，可对**该最终图片 DOM 已展示的 currentSrc（blob URL）**使用 Ego `page.fetch(observedSrc,{saveAs:绝对路径})`，当次成功取得原图。只读取已展示的资源，不拼内部接口、不提取凭据；失败则说明未保存。
- 保存后按实际 MIME 选扩展名，检查文件存在、实际像素及视觉内容；不得只改文件名冒充 2K/4K。

完整图片生成与简单文字成功不证明上传、多图编辑、复杂前端任务或长期稳定性已验收。
