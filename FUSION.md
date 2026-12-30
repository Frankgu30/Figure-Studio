# PaperBanana 与 CraftEditor 融合程序

本机界面和多模型配置见 [本地试用指南](LOCAL_TEST.md)。双击 `start.bat` 后，第一步生成候选图并停在预览。选定图片后，手动启动第二步。也可只载入历史记录或上传位图。下文保留原来的 Codex 默认命令，两个入口都可用 `--models` 指定 API 或混合配置。

PaperBanana 用已登录的 Codex 生成框架图。CraftEditor 用 Codex 处理视觉理解、图像清理和 SVG 组装，用本机 SAM3 分割和定位素材。转换完成后，Codex 按 PaperBanana 的绘图意见核查成图的文字与连线，由程序执行补丁。

请先按[安装指南](README.md)完成安装，再在项目根目录打开 PowerShell。以下命令使用 `PaperBanana\.venv`、`.crafteditor\editor-venv`、SAM3 环境和 `.crafteditor\models\sam3.pt`。两个运行入口沿用现有的 Codex 登录方式。

位图转换通过 `127.0.0.1` 连接同一台电脑上的 SAM3 和 Codex 网关。若运行环境报 `WinError 10013` 并拒绝本机回环连接，请在具有 `localhost` 访问权限的普通 Windows PowerShell 中运行转换命令。交接文件导出本身是本地文件操作。

## 阶段一 · 导出已有结果或生成新图

若已有 PaperBanana 绘图结果，把示例中的 `results.json` 路径替换为实际文件路径。首次使用时可以跳到下一段生成新图。

```powershell
$editor = '.\.crafteditor\editor-venv\Scripts\python.exe'
& $editor .\figure_handoff.py `
  --results .\crafteditor-results\example\results.json `
  --candidate 1 --out-dir .\crafteditor-results\fusion-input\candidate-1
```

要生成新图，请先在项目根目录准备 `method.txt`，并将示例图注替换为实际绘图目标。`--method-file` 接收 UTF-8 正文，`--caption` 设置绘图范围，`--handoff-dir` 输出每张候选图的交接包。

```powershell
$editor = '.\.crafteditor\editor-venv\Scripts\python.exe'
$paperbanana = '.\PaperBanana\.venv\Scripts\python.exe'
& $paperbanana .\run_paperbanana_codex.py `
  --method-file .\method.txt --caption 'Overview of the inference pipeline.' `
  --candidates 1 --critic-rounds 3 --output-dir .\crafteditor-results\example `
  --handoff-dir .\crafteditor-results\fusion-input
```

交接包含 `paperbanana.png` 和 `handoff.json`。清单记录最终选中图的字段、校验值、正文、图注、绘图说明和审图记录。Stylist 和 Critic 在已有调用中附带可选的 `crafteditor_hints`，只保存与选中位图对应的素材方位、关键文字和有向连线提示。缺少短清单时仍可使用原有描述交接。

已有结果可用 `--build-hints` 补齐缺失的短清单。它只调用一次已登录的 Codex，读取最终选中的绘图说明和对应审图意见。

如果历史结果已经包含旧清单，可将下方命令中的 `--build-hints` 换成 `--refresh-hints` 并指定新输出目录。该开关调用一次 Codex 重建含语义 ID 的清单，沿用同一张选中位图，不触发生图或 CraftEditor 转换。默认导出不会额外调用模型。

```powershell
& $editor .\figure_handoff.py `
  --results .\crafteditor-results\example\results.json `
  --candidate 1 --out-dir .\crafteditor-results\fusion-input\mini-hints --build-hints
```

## 阶段二 · 给 CraftEditor 传递绘图上下文

```powershell
$handoff = '.\crafteditor-results\fusion-input\candidate-1\handoff.json'
& $editor .\run_crafteditor_codex.py --handoff $handoff `
  --out-dir .\crafteditor-results\fusion-guided
```

使用 `--handoff` 时默认启用以下两项功能，无需开启 `--correct`。绘图位置仍以选中位图为准。

### 关键节点和连线的语义 ID

Stylist 在现有调用中生成短清单，Critic 会收到上一轮的节点、连线和公式 ID，便于复用同一元素的 ID。每份清单最多包含 6 个素材、8 个标签、16 个节点、8 条有向边和 4 个公式。以下为 `drawing.crafteditor_hints` 的示例。

```json
{
  "assets": [{"name":"input photo","type":"photo","location":"left"}],
  "nodes": [{"id":"enc","text":"Encoder","panel":"a"}, {"id":"out","text":"Output","panel":"a"}],
  "edges": [{"id":"flow","from":"enc","to":"out","source_port":"right","target_port":"left","condition":"mode 1"}],
  "formulas": [{"id":"loss","latex":"L_1","panel":"a","location":"footer"}]
}
```

程序过滤冲突 ID 和引用未知节点的边。旧清单里的 `connections` 在读取时按顺序生成临时 ID，原文件保持不变。旧描述中“每个卷积块”之类的泛称不能唯一定位到具体实例，建议新实验给同名模块各自分配 ID 和位置。

骨架生成和修订共用这份清单。可在 SVG 中查找 `data-pb-id`、`data-source`、`data-target` 和 `data-latex`。程序用带单向 marker 的 path、line 或 polyline 的端点和模块边界检查方向与端口，把当前已采纳版本的异常带入已有修订调用。`verified_geometry` 表示几何检查通过。条件和 LaTeX 作为元数据保留，程序没有验证其数学含义。遇到重复标签、多段独立路径、旋转等无法可靠定位的情况，会保留待核查状态。

### 素材分流

CraftEditor 在已有素材描述调用中标注类型与归一化位置。程序将可靠的匹配框换算到原图，写入 `processing/caption/stage2_simple_bbox.json`。缺少匹配编号的独立候选框仅用于尝试原图裁剪。

| 素材 | 默认处理 |
|---|---|
| 矩形照片、热图、样本缩略图 | 在候选框附近检查四边对比度，边界可靠时直接从原图裁剪 PNG |
| 插画、不规则图标、边界不明确的照片 | 走原有 SAM3 定位和分类提取流程，检查裁剪尺寸、透明度和重复位置 |
| 表格、矩阵、网络层堆叠、箭头、文字和公式 | 交给骨架阶段绘制可编辑的 SVG 元素 |

当所有已识别素材都能直接裁剪或交给骨架时，跳过 SAM3 定位和分类调用。运行器仍按原流程启动本地 SAM3 服务。修订时程序按素材 ID 恢复经校验的图片与位置，移除额外图片和外部图片引用。文字锚点、箭头端点落入图片内部仅产生重叠提示。

| 结果目录内的文件 | 用途 |
|---|---|
| `processing/asset_routes.json` | 逐项记录分流、定位框和异常原因 |
| `processing/routed_pairs.json` | 实际交给骨架与素材注入阶段的清单 |
| `compose/handoff_bindings.json` | 保存语义清单、各候选的核查结果及最终选中版本的独立核查结果 |

用同一个交接包做 A/B 时，添加 `--legacy-drawing-context` 运行旧描述交接组。默认使用分阶段短清单。两个模式使用不同的转换缓存键。`codex_usage.jsonl` 记录转换网关中已完成调用的输入、缓存输入、输出 token 及耗时。

未提供 `--handoff` 时可直接使用旧的位图入口。传入 `--sam-only` 可用原图直接做定位，跳过 AI 图像清理。

### 本地 PaddleOCR

CraftEditor 在骨架生成和预览检查时自动使用同一虚拟环境里的 PaddleOCR。Windows CPU 环境使用以下经过验证的版本。

```powershell
python -m pip --python $editor install paddleocr==3.3.2 paddlex==3.3.13 paddlepaddle==3.2.0
```

识别模型默认缓存在 `.crafteditor/paddle-cache/official_models/`。重新转换早期用模型读字的样例时，使用新的 `--out-dir`，避免读到旧结果目录中的空 `paddle_texts.json`。

## 阶段三 · 核查箭头与图内文字

在转换命令上加 `--correct`，转换完会继续检查**箭头的起点、终点和方向，以及图内文字**。也可单独处理已有的 CraftEditor SVG，省去重新生成和分割。

核对清单仅使用 PaperBanana 最终采用的绘图描述，以及与选中图对应的审图意见。清单包含节点名、箭头起点和终点、连线方向、箭头旁文字和分区标题。两份材料冲突时，以最终采用的绘图描述为准。其他轮次审图意见仅用于定位待复核问题。`--correct` 的模型请求使用这些绘图意见、SVG 元素和渲染预览。

```powershell
& $editor .\run_crafteditor_codex.py --handoff $handoff `
  --out-dir .\crafteditor-results\fusion-final --correct

& $editor .\run_crafteditor_codex.py --handoff $handoff `
  --correct-svg .\crafteditor-results\paperbanana\candidate-1\final.svg `
  --out-dir .\crafteditor-results\fusion-correction-only
```

`corrected` 子目录保存以下结果。

| 文件 | 内容 |
|---|---|
| `final.svg`、`final.png` | 纠错后的可编辑 SVG 和渲染预览 |
| `before.png` | 原 SVG 的渲染结果，用来观察局部改动 |
| `source_graph.json` | 用于核对的节点、箭头方向、条件、图内文字及对应的 PaperBanana 引句 |
| `corrections.json` | 元素绑定、候选修改、通过修改、拒绝原因和最终视觉复核 |

自动修补覆盖可可靠定位的文字错误、漏连、反向和连错端点。边的端点来自 SVG 中已绑定模块的边界。缺失标签、图片内的文字、复杂多段文字、重叠模块、自环或无法可靠识别的箭头会列为待确认项。重建产物中的插画沿用 CraftEditor 的 SVG 素材嵌入机制。

## 实验开关

四组使用同一份交接包、同一模型和分别指定的结果目录。`--no-drawing-context` 控制转换期间是否传入绘图上下文。转换后的 `--correct` 统一依据交接包中的 PaperBanana 绘图意见。

| 组别 | 命令开关 |
|---|---|
| A · 位图转换 | `--handoff … --no-drawing-context` |
| B · 带绘图上下文 | `--handoff …` |
| C · 位图转换后按绘图意见纠错 | `--handoff … --no-drawing-context --correct` |
| D · 完整融合 | `--handoff … --correct` |

定向测试使用模拟模型回复和真实 CraftEditor 组装及渲染流程，覆盖提示传递、原图裁剪、SAM3 候选选择、反向箭头、丢图恢复、SVG 补丁和局部回退。

```powershell
& $editor -B -X utf8 -m unittest -v test_figure_fusion test_figure_routing
```
