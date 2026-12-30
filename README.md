# Figure Studio

在 Windows 上把论文方法画成科研配图。用 **PaperBanana** 生成并挑选候选图，再按需用 **CraftEditor + SAM3** 转成可编辑的 SVG。已有图片也可以直接转换。

## 1. 安装与启动

适用于 **Windows 10 / 11 x64**。安装器会自动准备 uv、Python 3.12 和项目依赖。模型调用可使用已登录的 Codex、API 或两者组合。

| 你的目标 | `install.bat` 选项 | 本机要求 |
| --- | --- | --- |
| 生成并下载图片 | `2` 仅 PaperBanana | 无需独立显卡或 SAM3 权重 |
| 生成图片并转为 SVG，或直接转换已有图片 | `1` 完整安装 | 支持 CUDA 12.8 的 NVIDIA 显卡和驱动、SAM3 权重 |
| 已装 PaperBanana，想增加 SVG 转换 | `3` 补装 CraftEditor 和 SAM3 | 同完整安装 |

1. 在 GitHub 点击 **Code → Download ZIP**，完整解压到可写的短路径。安装后请保留项目位置。
2. 双击 **`install.bat`**，按上表选择安装方式。下载源默认选 `1` 官方源，选 `2` 可切换到清华 PyPI 镜像和 HF-Mirror 数据集。
3. 如需 SVG，按下方说明配置权重。安装完成后双击 **`check.bat`**。仅绘图时，基础环境正常即可。
4. 双击 **`start.bat`**，保留启动窗口。若浏览器没有自动打开，访问窗口中显示的本机网址。按 `Ctrl+C` 停止服务。

### SAM3 权重（仅 SVG 转换需要）

完整安装和补装时会显示权重菜单。也可以稍后运行 `install.bat` 选 `6`。

- **直接下载**　在权重菜单选 `4`，阅读并确认符合[魔搭社区](https://www.modelscope.cn/models/facebook/sam3)的使用条件后开始下载。
- **手动导入**　选 `1` 打开魔搭社区，或选 `2` 打开 [Hugging Face](https://huggingface.co/facebook/sam3)。按平台要求获取原版 `sam3.pt`，再选 `3` 输入或拖入文件路径。
- **暂时跳过**　按回车，之后仍可使用 PaperBanana。

权重约 3.45 GB。安装器会校验 SHA-256，文件保存在 `.crafteditor/models/sam3.pt`。

## 2. 配置模型

打开网页顶部的 **模型选择** 标签页。

**使用 Codex**　按 [Codex CLI 安装指南](https://developers.openai.com/codex/cli/) 安装并登录，重启工作台。在 **默认服务商与模型** 中选择账号可用的 Codex 模型。

**使用 API**　每个服务商只需添加一次。

1. 展开 **服务商管理**，选择 **＋ 新增服务商**。选择 DeepSeek、OpenAI、Gemini 或 Groq 预设，工作台会自动填写 Base URL 和协议。
2. 填入 API Key，点击 **⚡ 测试连接** 获取模型列表。若服务商不提供列表，可手动填写模型 ID，每行一个。
3. 点击 **应用到列表**。工作台会自动保存服务商及模型列表。默认勾选记住密钥，密钥由当前 Windows 账户加密保存。

**分配模型**　先选默认模型，再按需为下列任务单独选择服务商和模型。未指定的分类跟随默认项。完成后点击 **保存模型配置**。

| 分类 | 负责的任务 | 所需能力 |
| --- | --- | --- |
| 轻量文本 | 图注、参考图检索 | 自动检索需要长上下文 |
| 视觉理解 | Critic 审图、图元识别、SVG 评分 | 读图与结构化输出 |
| 高级推理 | 绘图规划、风格调整、SVG 修订 | 多图理解与长文本输出 |
| 图像生成 | 生成候选图、清理图片 | 生图，开启清理时还需支持图片编辑 |

例如，默认使用 Codex，仅将 **轻量文本** 设为 DeepSeek。要单独指定某个步骤的模型，点击 **⚙ 自定义详细配置**。

> 测试连接成功仅表示能读取模型列表。请确认所选模型支持对应任务。生成时，相关论文内容和图片会发送给你选择的模型服务。

## 3. 生成与编辑

### PaperBanana · 从论文生成图片

1. 粘贴方法正文，或上传 `.pdf`、`.docx`、`.tex`。**请只上传方法部分**。工作台会导入全部可提取文字，TeX 注释也会保留。
2. 手写 **图注或绘图目标**，或点击 **根据方法生成图注** 后再编辑。例如「从左到右展示输入、特征提取、融合与分类，突出两条分支的连接关系。」
3. 调整参数，点击 **生成候选图**。默认生成 1 张，开启自动参考图检索，Critic 最多审阅 3 轮。
4. 点击候选图预览并下载。**生成后会停在预览页**，需要 SVG 时再点击 **前往 CraftEditor →**。

首次试跑可关闭参考图检索并把 Critic 设为 `0`，减少模型用量。稍后可在 **或打开历史结果** 中选择记录，点击 **载入预览** 继续。

### CraftEditor · 转换为可编辑 SVG

1. 确认选中的候选图，或勾选 **单独转换我上传的图片** 并上传位图。
2. 设置 SVG 最多修订轮数（默认 3 轮）。若模型不支持图片编辑，可勾选 **跳过 AI 图片清理**。
3. 点击 **开始转换 SVG**，完成后查看预览并下载 SVG。

任务结果保存在 `crafteditor-results/studio/`，其中可能包含论文正文和图片。分享前请检查文件内容。

## 常见问题

| 问题 | 处理方法 |
| --- | --- |
| 安装中断或缺少依赖 | 关闭工作台，运行 `install.bat` 选 `4` 修复。日志位于 `.installer/setup-*.log` |
| 参考图库下载失败 | 先关闭 **参考图检索**，稍后运行修复 |
| SVG 转换无法启动 | 运行 `check.bat` 检查 CUDA 和权重。缺少权重时运行 `install.bat` 选 `6` |
| 更新依赖 | 运行 `install.bat` 选 `5`，按当前项目锁定版本更新。请保留 `.installer/python/` |

<details>
<summary>可选的 PowerShell 安装命令</summary>

在项目根目录按需选择一条命令运行。

```powershell
# 仅安装基础功能，跳过参考图库
.\scripts\install.ps1 -Mode paper -SkipData

# 完整安装，使用镜像源，稍后再配置权重
.\scripts\install.ps1 -Mode full -Source china -SkipWeights

# 导入已下载的权重，请替换为实际文件路径
.\scripts\install.ps1 -Mode weights -WeightFile ".\sam3.pt"

# 检查环境
.\scripts\install.ps1 -Mode check
```

</details>

[详细配置与测试](LOCAL_TEST.md) · [命令行绘图与转换](FUSION.md) · [模型配置示例](models.example.json)
