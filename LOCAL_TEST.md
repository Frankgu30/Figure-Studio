# Figure Studio 本地试用

首次使用请先阅读[安装指南](README.md)，运行 install.bat。已有环境可以通过 check.bat 自检。

在项目根目录双击 `start.bat`。请保留启动窗口，等待浏览器打开本机页面。若浏览器没有自动打开，可以复制窗口里显示的 `http://127.0.0.1:端口`。结束时在窗口按 Ctrl+C。

## 切换工作区

工作台默认打开 **PaperBanana**。顶部有三个标签页，切换时保留当前页面的输入、参数和选图。

- **模型选择** 集中管理服务商、默认模型、四类模型和六项详细配置，供两个步骤共用。各列表可输入关键词筛选。
- **PaperBanana** 负责论文输入、图注、生成参数、候选图和历史结果。点击顶部“上传 PDF / Word / LaTeX”可展开导入区。
- **CraftEditor** 显示已选位图、转换设置和 SVG 结果。可以直接上传自己的位图。

## 预览和选择图片

1. 新安装的工作台没有历史图片。请先生成候选图，或在 CraftEditor 中勾选“单独转换我上传的图片”。有历史结果后，可在 PaperBanana 中选择记录并点击“载入预览”。
2. 点击任意一张图片，再点“前往 CraftEditor →”检查选图与预览。也可直接在 CraftEditor 页的下拉框里更换编号。载入、预览、下载、选图和切换页面都不请求模型，历史结果保持原样。
3. 需要 SVG 时再点击“开始转换 SVG”。此时按页面上当前的模型设置运行 CraftEditor。勾选“单独转换我上传的图片”可以跳过 PaperBanana，此时没有绘图上下文和基于交接的纠错。

## 输入论文方法与图注或绘图目标

1. 直接在 **论文方法** 框中粘贴正文，或上传带文字层的 PDF、Word `.docx`、LaTeX `.tex`。**请只上传论文的方法部分**。工作台会在本机读取整个文件的可提取文字，替换方法框内容，不筛选章节或页码。上传不会调用模型，已有图注会保留。
2. 核对方法正文、变量和公式。需要画局部模块时，可以直接编辑正文，并在 **图注或绘图目标** 中写清想展示的内容。
3. 可以直接手写图注或绘图目标，也可选择图注语言后点击 **根据方法生成图注**。生成时使用方法框的当前内容和语言选项，默认调用轻量文本模型。生成结果会替换图注框原文，可继续修改。上传新文件后请核对旧图注是否仍适用。
4. 确认两个输入框后点击 **生成候选图**。绘图以当前显示的方法和图注或绘图目标为准。

TeX 按 UTF-8（含 BOM）或 GB18030 读取，保留命令、公式和注释。工作台不编译源码，也不会展开 `\input` 或 `\include`。如使用多文件项目，请上传实际包含方法正文的文件。生成图注或候选图前，请移除不希望发送给模型的注释。

PDF 解析使用基础环境中的 pypdf，旧版安装可回退到 CraftEditor 环境，Word 直接读取正文和表格文字。文件大小上限为 64 MB。旧式 `.doc` 请先另存为 `.docx`。扫描件请先做 OCR，加密文件请先解除保护。多栏排版、换行断词和复杂公式可能需要手动修正。原文件可能留在 Gradio 本机临时缓存中。

## 生成新图

填写论文方法和图注，在第一步调整张数、Critic 最多轮数、比例、目标图宽和参考图检索。默认使用 Codex、1 张候选、最多 3 轮 Critic、16:9、7–9 cm，开启自动参考图检索。建议首次跑通时把 Critic 设为 0。自动检索的输入可能达到数 MB，随机参考和自动检索还会向视觉服务传递参考图。

点击“生成候选图”后等待页面下方的任务状态更新。上游会绘制规划版和风格版，Critic 有修改意见时还会重绘。候选数量指最终候选数，实际生图请求可能更多。Critic 可以提前结束。比例和图宽是绘图目标，实际像素受所选服务约束。

生成结束后可以直接下载候选位图，关闭页面或稍后从历史记录继续。**只有第二步的按钮会启动 CraftEditor 和本机 SAM3。** 勾选“跳过 AI 图片清理”可省去图片编辑请求。SVG 默认最多修订 3 轮，与第一步 Critic 独立。文字与箭头核查会额外调用模型。

## 模型配置

### 添加服务商与选择模型

1. 在 **模型选择 → 服务商管理** 中选择 **＋ 新增服务商**。从 **服务商预设** 选择 DeepSeek、OpenAI、Gemini 或 Groq。工作台会填入名称、Base URL 和协议，只需填写对应的 API Key。切换预设会清空输入框中的密钥和模型列表。
2. 点击 **应用到列表**，工作台会自动保存本次新增或修改的服务商、模型列表和勾选记住的密钥。模型 ID 留空时会自动获取列表。也可以先点 **⚡ 测试连接**，查看模型并按需修改，再应用。测试连接本身不会保存。要添加下一家服务商，在管理服务商列表里再次选择 **＋ 新增服务商**。
3. 设置 **默认服务商与模型**。四类下拉框初始为 **跟随默认**，可独立选择任一「服务商 · 模型」。例如默认用文本 API，视觉理解与高级推理选 Codex，图像生成选另一家图片 API。切换默认值只影响跟随项。
4. 修改默认项、四类模型、详细配置或移除服务商后，点击 **保存模型配置** 记录这些变化。如果只添加或修改服务商，应用成功后即可关闭。移除已被选用的模型前，先改选其他项并保存。

### 连接测试与模型列表

- 测试连接只向当前服务商发出一次 `GET /models` 请求。成功表示能读取目录，具体模型的调用权限、余额和生图能力仍需按实际任务验证。不会在输入密钥或打开页面时请求服务商。
- 刷新列表会去重，并保留已有 ID。失败时原列表不变。如果服务商没有开放模型列表接口，可以手动填写模型 ID，每行一个或用逗号分隔，再点 **应用到列表**。
- DeepSeek 和 Groq 预设用于对话任务。图像生成请另选支持生图的模型。OpenAI 和 Gemini 预设使用 Images API 生图，具体模型能否编辑图片取决于服务商支持情况。
- 如需使用代理地址、其他兼容接口或不同的图片协议，请选 **自定义 API**。Codex CLI 使用本机登录和模型列表，可补充自定义模型 ID。
- 官方接口参考见 [DeepSeek](https://api-docs.deepseek.com/api/list-models/)、[OpenAI](https://developers.openai.com/api/reference/resources/models/methods/list)、[Gemini](https://ai.google.dev/gemini-api/docs/openai#list-models) 和 [Groq](https://console.groq.com/docs/models)。

### 密钥和旧版配置

- 每家服务商单独管理密钥，即使地址相同也互相独立。编辑时留空沿用该服务商原地址的密钥，换地址时需重新填写。密钥不会回填到浏览器。
- 默认勾选 **应用时记住此密钥**。取消勾选后点击 **应用到列表**，只在当前页面使用此密钥，本机配置中该服务商原有的密钥也会被清除。勾选 **移除此密钥** 后应用，可同时清除本页和本机保存的密钥，服务商端的密钥仍然有效。**清除本机配置** 会删除整份本机配置，恢复初始状态。
- 旧版单服务商配置在载入时自动转换，原 API 会出现在服务商列表中，已选模型和齿轮覆盖项按原设置保留。若看到「请补充模型 ID」，请在管理面板补齐模型列表并检查各分类。新版保存后请使用新版工作台打开。
- 工作台通过 Windows 当前用户的 [DPAPI](https://learn.microsoft.com/en-us/windows/win32/api/dpapi/nf-dpapi-cryptprotectdata) 加密整份配置，保存在 `%LOCALAPPDATA%\FigureStudio\models.dat`，位于项目目录之外。请在自己的 Windows 账户下使用。能访问正在运行的本机工作台的人可以发起模型调用，共用电脑建议取消记住密钥。

### 调用方式

- Codex 使用本机已登录的 CLI。若没有自动找到，可在 PowerShell 中设置 `$env:FIGURE_CODEX_PATH` 为 CLI 完整路径后运行 `.\start.bat`。请选择当前账号支持的模型。
- API 使用 OpenAI 兼容接口。填写包含版本路径的 Base URL、API Key 和本次所需模型名。聊天与视觉走 `/chat/completions`。Images 协议走 `/images/generations` 与 `/images/edits`，要求返回 `data[0].b64_json`。多模态 Chat 协议通过 `modalities` 请求图片，要求返回内嵌的 base64 图片。仅返回远程图片链接的接口暂不支持。
- 任务子进程通过不同的环境变量接收服务商密钥，任务目录的模型配置和命令文件不保存密钥。

| 默认分类 | 使用环节 | 选择提示 |
|---|---|---|
| 轻量文本模型 | 生成图注、自动检索、手动补全交接清单 | 自动检索需要长上下文 |
| 视觉理解模型 | Critic、清理方案与检查、图元描述与分类、SVG 评分 | 需要看图和结构化输出 |
| 高级推理模型 | Planner、Stylist、SVG 骨架与修订、文字与连线纠错 | 需要多图理解与长文本输出 |
| 图像生成模型 | 生成候选图、图片清理 | 开启清理时需要图片编辑能力 |

点击 **⚙ 自定义详细配置** 后，可从同一列表中为任一细分项选择具体模型，覆盖该项全部步骤。选择 **跟随分类** 可撤销单项覆盖。收起菜单后覆盖仍生效，齿轮旁显示生效项。**全部恢复跟随** 只重置六项详细配置。

| 详细配置 | 覆盖范围 | 配置文件中的名称 |
|---|---|---|
| 论文文本、检索与图注 | 图注、检索、清单补全、无图规划及润色 | `text` |
| 带图规划与 Critic | 带参考图的规划和候选图审阅 | `vision` |
| 生成候选图 | PaperBanana 的全部生图请求 | `generate` |
| 图片清理 | CraftEditor 的图片编辑请求 | `edit` |
| 视觉分析与 SVG 重建 | CraftEditor 的视觉分析、评分、SVG 编写与修订 | `svg` |
| 文字与连线纠错 | 选中候选图后按绘图说明进行的额外纠错 | `correct` |

**用量提示**　当前 PaperBanana 完整流程会分别渲染规划稿和润色稿，即使 Critic 设为 0，单个候选也可能调用两次生图。审阅后若发生修改还会重绘。模型分类仅改变各步骤所用的模型，具体用量取决于候选数、审阅轮次、图片和文本长度。

## 文件和运行环境

任务保存在 `crafteditor-results/studio/`。每次生成和转换均创建新目录。生成目录里的 `paperbanana/results.json` 可用于恢复，`handoff/candidate-N/` 保存候选 PNG 和绘图清单。转换结果在 `conversion/<图像编号>/final.svg` 与 `final.png`，启用纠错后优先展示 `conversion/corrected/` 中的文件。任务目录还会保存模型配置、命令、日志和论文内容，请按研究资料妥善保管。

本地版沿用当前 Windows 项目的三个虚拟环境。页面和第一步使用 `PaperBanana/.venv`，转换使用 `.crafteditor/editor-venv` 和 `.crafteditor/sam3-venv`，权重位于 `.crafteditor/models/sam3.pt`。本地转换仍需要 CUDA。Codex 和 API 调用会把对应的论文、描述或图片发送到所选服务。

## 命令行与测试

原有命令见 [FUSION.md](FUSION.md)。不传 `--models` 时保留 Codex 默认行为。两个入口和交接清单补全命令均可传 `--models .\models.example.json`。使用前复制模板并替换占位名称，通过 `FIGURE_API_KEY` 环境变量提供密钥。`mode` 可填 `codex`、`api` 或 `mixed`。四类默认值写在 groups 中，依次为 light、visual、reasoning、image。routes 留空即跟随分类，例如只覆盖图片清理可填 `"routes": {"edit": {"backend": "api", "model": "YOUR_EDIT_MODEL"}}`。旧版只有 routes 的配置仍可使用。命令行可以在各 route 中分别覆盖 `base_url`、`key_env`、`model`、`image_protocol`、`size` 或 `codex_model`。本机无鉴权 API 可显式设置空的 `key_env`。

```powershell
& .\PaperBanana\.venv\Scripts\python.exe -B -X utf8 -m unittest -q test_figure_models test_figure_preferences test_figure_discovery test_figure_workflow.WorkflowTests.test_manual_and_generated_caption_inputs
& .\.crafteditor\editor-venv\Scripts\python.exe -B -X utf8 -m unittest -q test_figure_document
& .\.crafteditor\editor-venv\Scripts\python.exe -B -X utf8 -m unittest -q test_figure_fusion test_figure_routing
$env:FIGURE_TEST_LOOPBACK = '1'
& .\.crafteditor\editor-venv\Scripts\python.exe -B -X utf8 -m unittest -q test_figure_workflow
```

最后一组使用临时本机服务替代外部 API，检查独立生成、手动选图、CraftEditor 视觉和编辑接口。它不加载 SAM3，不发送真实论文，也不验证在线服务的账号权益。
