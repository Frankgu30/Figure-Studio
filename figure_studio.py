"""Two-step local UI. Run with the PaperBanana virtual environment."""
import argparse
import importlib.util
import os
import shutil
import subprocess

os.environ["GRADIO_ANALYTICS_ENABLED"] = "False"
os.environ["NO_PROXY"] = "127.0.0.1,localhost," + os.environ.get("NO_PROXY", "")
import gradio as gr

import figure_preferences as prefs
import figure_environment as environment
import figure_providers as providers
import figure_workflow as jobs
from figure_caption import draft_caption
from figure_document import extract_local
from figure_models import GROUPS, ROLES

GROUP_INFO = {
    "light": "论文图注、参考图检索、交接清单补全",
    "visual": "Critic 审图、清理检查、图元识别与 SVG 评分",
    "reasoning": "Planner 规划、Stylist 润色、SVG 重建与纠错，需支持看图",
    "image": "生成候选图与图片清理，Codex 通过内置工具生图",
}
DETAILS = {
    "text": ("论文文本、检索与图注", "图注与检索用轻量文本，无图规划与润色用高级推理"),
    "vision": ("带图规划与 Critic", "带图规划用高级推理，Critic 用视觉理解"),
    "generate": ("生成候选图", "跟随图像生成模型"),
    "edit": ("图片清理", "跟随图像生成模型，需支持图片编辑"),
    "svg": ("视觉分析与 SVG 重建", "分析与评分用视觉理解，SVG 编写与修订用高级推理"),
    "correct": ("文字与连线纠错", "跟随高级推理模型"),
}
CSS = """
.gradio-container {max-width: 1240px !important; margin: auto; padding-bottom: 48px !important}
#mast {display:flex;align-items:center;justify-content:space-between;padding:18px 0 14px;gap:16px}
#mast h1 {font-size:25px;line-height:1.2;font-weight:700;letter-spacing:-.7px;margin:0}
#mast b {color:#0d9488}
#mast span {font-size:13px;color:var(--body-text-color-subdued)}
#mast small {font-weight:600;color:#0f766e;background:#ccfbf1;padding:6px 12px;border-radius:22px;white-space:nowrap}
#workspace [role="tablist"] {gap:4px}
#workspace [role="tab"] {flex:1;justify-content:center;min-height:44px;font-weight:600;font-size:15px}
#workspace [role="tab"][aria-selected="true"] {color:var(--primary-700);background:var(--primary-50)}
#workspace [role="tabpanel"] {padding:18px 0}
#provider-test {align-self:center; height:40px; margin:10px; border-radius:8px; font-size:14px}
.task-log textarea {font-family:Consolas,monospace;font-size:12px}
@media(max-width:680px){
  #mast small{display:none}
  #workspace [role="tab"] {padding:8px 3px;font-size:13px}
  #workspace [role="tabpanel"] {padding:10px 0}
}
"""


def read_paper(path):
    if not path:
        raise gr.Error("请上传 PDF、Word 或 LaTeX 文稿。")
    try:
        python = jobs.PAPER if importlib.util.find_spec("pypdf") else jobs.EDITOR
        text, pages, empty = extract_local(str(path), python)
        if str(path).lower().endswith(".tex"):
            return text, f"已载入完整 LaTeX 源码，共 {len(text)} 个字符。保留注释，未展开外部文件。请核对后再生成。"
        source = f"PDF 共 {pages} 页" if pages else "Word 文稿"
        note = f"{source}，已载入全部可提取文字，共 {len(text)} 个字符。请核对正文、公式和图注。"
        if empty:
            note += f" 其中 {empty} 页未提取到文字，扫描页请先做 OCR。"
        return text, note
    except (OSError, ValueError) as exc:
        raise gr.Error(str(exc)) from None


def make_caption(method, language, *models):
    try:
        config, key = providers.settings(*models)
        return draft_caption(method, language, config, key)
    except (OSError, ValueError, RuntimeError) as exc:
        raise gr.Error(str(exc)) from None


def gallery_values(items):
    return [(str(path.parent / "paperbanana.png"), label) for label, path in items.items()]


def gallery_result(items, note):
    return (items, gallery_values(items), gr.update(choices=list(items), value=None),
            note + "  点击图片选中，按需前往 CraftEditor。", gr.update(choices=jobs.history()), None, None)


def generate(method, caption, ratio, count, rounds, retrieval, size, *models):
    try:
        if retrieval != "none" and not environment.references():
            raise ValueError("参考图库缺失，请运行 install.bat 补装，或将参考图检索改为关闭。")
        config, key = providers.settings(*models)
        job, args = jobs.prepare_generation(method, caption, ratio, count, rounds, retrieval, size, config)
        yield {}, [], gr.update(choices=[], value=None), "正在启动 PaperBanana…", gr.skip(), None, None
        for log in jobs.execute(job, args, key):
            yield gr.skip(), gr.skip(), gr.skip(), log, gr.skip(), gr.skip(), gr.skip()
        items = jobs.candidates(job / "paperbanana" / "results.json", job / "handoff")
        yield gallery_result(items, f"已生成 {len(items)} 张，保存在 {job}。")
    except (ValueError, RuntimeError, OSError, KeyError) as exc:
        raise gr.Error(str(exc)) from None


def restore(name):
    try:
        return gallery_result(jobs.restore(name), "已载入历史结果，未调用模型。")
    except (ValueError, RuntimeError, OSError, KeyError) as exc:
        raise gr.Error(str(exc)) from None


def select(items, evt: gr.SelectData):
    labels = list(items)
    return labels[evt.index] if evt.selected and 0 <= evt.index < len(labels) else None


def to_editor(items, selection):
    if selection not in items:
        raise gr.Error("请先点击一张候选图，或直接切换到 CraftEditor 上传位图。")
    return gr.update(selected="editor"), False


def show_source(items, selection, standalone):
    if standalone or selection not in items:
        return gr.update(visible=False, value=None)
    return gr.update(visible=True, value=str(items[selection].parent / "paperbanana.png"))


def convert(items, selection, upload, standalone, sam_only, correct, context, iters, *models):
    try:
        missing = environment.missing_editor()
        if missing:
            raise ValueError("请运行 install.bat 配置以下项目：" + "、".join(missing))
        config, key = providers.settings(*models)
        job, args = jobs.prepare_conversion(items, selection, upload, standalone, sam_only, correct, context, iters, config)
        source = "上传的图片" if standalone else selection
        yield f"正在转换{source}，准备本地 SAM3…", None, None
        for log in jobs.execute(job, args, key):
            yield log, gr.skip(), gr.skip()
        png, svg = jobs.converted(job)
        yield f"{source} 转换完成，文件保存在 {svg.parent}", str(png), str(svg)
    except (ValueError, RuntimeError, OSError, KeyError) as exc:
        raise gr.Error(str(exc)) from None


def model_panel(ui, models_tab):
    initial, default_id, _ = providers.initial()
    directory = gr.State(initial)
    events = dict(queue=False, show_progress="hidden", api_visibility="private")

    def options(catalog):
        return [(label, value) for value, label in catalog.items()]

    def editor_options(book):
        return [("＋ 新增服务商", "new")] + [
            (p.name + (" · API" if p.kind == "api" else " · 本机 CLI"), uid) for uid, p in book.items()]

    def preset_options(new=True):
        options = [(item, item) for item in providers.PRESETS] + [("自定义 API", "custom")]
        return options + [("Codex CLI", "codex")] if new else options

    def model_options(catalog, main, custom):
        first = ("跟随分类", providers.INHERIT) if custom else (
            "跟随默认 · " + catalog[main], providers.FOLLOW)
        return [first, *options(catalog)]

    catalog = providers.catalogue(initial)
    with gr.Accordion("服务商管理 · 添加或编辑", open=False):
        kind = gr.State("api")
        with gr.Row():
            edit = gr.Dropdown(editor_options(initial), value="new", label="管理服务商", interactive=True, min_width=210)
            preset = gr.Dropdown(preset_options(), value="custom", label="服务商预设", interactive=True, min_width=170)
            name = gr.Textbox(label="服务商名称", placeholder="如 实验室 API", interactive=True, min_width=170)
        with gr.Group() as api_panel:
            with gr.Row():
                base = gr.Textbox(label="Base URL", placeholder="选择预设自动填写，或输入自定义地址", interactive=True)
                key = gr.Textbox(type="password", label="API Key", placeholder="输入此服务商的密钥", interactive=True)
                test = gr.Button("⚡ 测试连接", scale=0, min_width=113, elem_id="provider-test")
            with gr.Row():
                remember = gr.Checkbox(value=True, label="应用时记住此密钥（Windows 账户加密）", interactive=True)
                forget = gr.Checkbox(label="移除此密钥", visible=False, interactive=True)
            with gr.Row():
                protocol = gr.Dropdown([("OpenAI 兼容 · 对话 + Images API", "images"),
                                        ("OpenAI 兼容 · 对话 + 多模态 Chat", "chat"),
                                        ("OpenAI 兼容 · 对话（不生图）", "none")],
                                       value="images", label="接口协议", interactive=True)
                size = gr.Textbox(label="Images API 尺寸（可选）", placeholder="如 1536x1024", interactive=True)
        feedback = gr.Markdown("点击「应用到列表」会自动保存服务商。")
        ids = gr.Textbox(label="模型 ID 列表（可选）", lines=2, max_lines=5, interactive=True,
                         placeholder="测试连接或留空应用即可获取模型。也可每行填写一个 ID，或用逗号分隔。")
        with gr.Row():
            apply = gr.Button("应用到列表", variant="primary", min_width=135, scale=0)
            remove = gr.Button("移除服务商", visible=False, min_width=135, scale=0)
    main = gr.Dropdown(options(catalog), value=default_id, label="默认服务商与模型", interactive=True,
                       info="四类模型可单独选择服务商与模型，未指定时跟随这里的默认项。")

    def grid(names, custom=False):
        controls = []
        for i in range(0, len(names), 2):
            with gr.Row():
                for item in names[i:i+2]:
                    label, info = DETAILS[item] if custom else (GROUPS[item], GROUP_INFO[item])
                    controls.append(gr.Dropdown(model_options(catalog, default_id, custom), label=label,
                                                info=info, interactive=True, min_width=255, filterable=True,
                                                value=providers.INHERIT if custom else providers.FOLLOW))
        return controls

    groups = grid(tuple(GROUPS))
    with gr.Row():
        gear = gr.Button("⚙ 自定义详细配置", scale=0, min_width=175)
        status = gr.Markdown("全部环节跟随四类模型")
    expanded = gr.State(False)
    with gr.Column(visible=False) as panel:
        with gr.Row():
            gr.Markdown("选择具体模型可覆盖该项全部步骤，收起菜单后仍生效。")
            reset = gr.Button("全部恢复跟随", scale=0, min_width=140)
        details = grid(ROLES, True)
    with gr.Row():
        save = gr.Button("保存模型配置", variant="primary", scale=0, min_width=150)
        clear = gr.Button("清除本机配置", scale=0, min_width=135)
        note = gr.Markdown("保存后，下次打开会自动载入。")
    gr.Markdown("列表按「服务商 · 模型」显示，两个步骤共用。密钥仅用于对应服务商和地址。")
    fields = groups + details
    models = [directory, main, *fields]
    editor = [edit, name, kind, api_panel, base, key, remember, forget, protocol, size, ids, remove, feedback, preset]
    draft = [edit, name, kind, ids, base, key, remember, protocol, size, forget]

    def summary(*values):
        active = [DETAILS[role][0] for role, pick in zip(ROLES, values) if pick != providers.INHERIT]
        return f"已自定义 {len(active)} 项　" + "、".join(active) if active else "全部环节跟随四类模型"

    def edit_fields(book, uid, message="", draft_provider=None):
        new = uid == "new"
        p = draft_provider or (providers.Provider("", "api") if new else book[uid])
        template = "codex" if p.kind == "codex" else providers.preset_for(p.base)
        custom = template == "custom"
        hint = "原地址可留空，换地址请填写新密钥" if p.key else "输入此服务商的密钥"
        if not message:
            message = "已配置密钥，修改地址需重新填写。" if p.key else "点击「应用到列表」会自动保存服务商。"
        return [gr.update(choices=editor_options(book), value=uid), p.name,
                p.kind, gr.update(visible=p.kind == "api"), gr.update(value=p.base, interactive=custom),
                gr.update(value="", placeholder=hint), p.remember, gr.update(value=False, visible=bool(p.key)),
                gr.update(value=p.protocol, interactive=custom), gr.update(value=p.size, visible=p.protocol == "images"),
                "\n".join(p.models), gr.update(visible=not new), message,
                gr.update(choices=preset_options(new or template == "codex"), value=template,
                          interactive=new or template != "codex")]

    def choose_preset(book, uid, template):
        if template == "custom":
            return edit_fields(book, uid, "请填写自定义服务地址和密钥。", providers.Provider("", "api"))
        title = "Codex" if template == "codex" else template
        used = {p.name.casefold() for ref, p in book.items() if ref != uid}
        label, index = title, 2
        while label.casefold() in used:
            label, index = f"{title} {index}", index + 1
        if template == "codex":
            return edit_fields(book, uid, "使用本机 Codex 登录，无需 API Key。", providers.Provider(label, "codex"))
        url, image_protocol = providers.PRESETS[template]
        provider = providers.Provider(label, "api", base=url, protocol=image_protocol,
                                      remember=book[uid].remember if uid in book else True)
        return edit_fields(book, uid, "填写 API Key 后即可应用。也可以先测试连接。", provider)

    def test_connection(book, uid, url, secret, drop_key, names):
        try:
            found = providers.discover(book, uid, url, secret, drop_key)
        except ValueError as exc:
            return gr.skip(), f"连接测试未通过。{exc}"
        merged = providers.ids([*found, *providers.parse_models(names)])
        extra = len(merged) - len(found)
        message = f"连接成功，已获取 {len(found)} 个模型。"
        if extra:
            message += f"另保留 {extra} 个已有 ID。"
        return "\n".join(merged), message + "点击「应用到列表」即可保存服务商。"

    def selections(book, default, *values):
        choices = providers.check_choices(book, default, values)
        updates = [gr.update(choices=options(choices), value=default)]
        for i, value in enumerate(values):
            updates.append(gr.update(choices=model_options(choices, default, i >= len(GROUPS)), value=value))
        return updates

    def render(book, default, values, message, uid="new", feedback_text=""):
        return [book, *selections(book, default, *values), *edit_fields(book, uid, feedback_text),
                summary(*values[len(GROUPS):]), message]

    def apply_provider(uid, title, source, names, url, secret, store, image_protocol, dimensions,
                       drop_key, book, default, *values):
        try:
            updated, uid = providers.update_provider(book, uid, title, source, names, url, secret,
                                                      store, image_protocol, dimensions, drop_key)
            p = updated[uid]
            default, values = providers.fill_missing(uid, p, default, values)
            message = "服务商已自动保存。"
            if p.kind == "api" and not providers.parse_models(names):
                message += f"已获取 {len(p.models)} 个模型。"
            if p.kind == "api":
                if p.key:
                    message += "密钥已加密保存。" if p.remember else "密钥仅本页使用，未保存。"
                else:
                    message += "未保存密钥，使用前请填写。"
            result = render(updated, default, values, "服务商已保存。修改模型选择后，请另外保存模型配置。", uid, message)
            prefs.save_provider(uid, p)
            return result
        except ValueError as exc:
            raise gr.Error(str(exc)) from None
        except OSError:
            raise gr.Error("服务商未应用，自动保存失败。请检查 Windows 账户及配置目录权限后重试。") from None

    def remove_provider(uid, book, default, *values):
        if uid not in book:
            raise gr.Error("请先选择要移除的服务商。")
        updated = {key: p for key, p in book.items() if key != uid}
        try:
            return render(updated, default, values, "服务商已移除，请保存模型配置。")
        except ValueError as exc:
            raise gr.Error(str(exc)) from None

    def save_profile(uid, title, source, names, url, secret, store, image_protocol, dimensions,
                     drop_key, book, default, *values):
        previous = book.get(uid, providers.Provider("", "api"))
        changed = (title.strip() != previous.name or names.strip() != "\n".join(previous.models).strip()
                   or source != previous.kind)
        if source == "api":
            changed = changed or (url.strip() != previous.base or secret.strip() or drop_key
                                  or store != previous.remember or image_protocol != previous.protocol
                                  or dimensions.strip() != previous.size)
        if changed:
            raise gr.Error("服务商信息尚未应用。请先在服务商管理中点击「应用到列表」，再保存模型配置。")
        try:
            prefs.save_profile(book, default, *values)
        except ValueError as exc:
            raise gr.Error(str(exc)) from None
        except OSError:
            raise gr.Error("保存失败，请检查 Windows 账户和本机目录权限。") from None
        count = sum(bool(p.key and p.remember) for p in book.values())
        return f"已保存 {len(book)} 个服务商，已加密保存 {count} 个密钥。"

    def restore_profile():
        try:
            return render(*prefs.load_profile(), "已载入本机配置。" if prefs.profile_path().exists()
                          else "保存后，下次打开会自动载入。")
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return {note: "无法载入本机配置，已使用默认设置。请确认 Windows 账户后再保存。"}

    def clear_profile():
        try:
            prefs.clear_form()
        except OSError:
            raise gr.Error("清除失败，请检查本机目录权限。") from None
        return render(*providers.initial(), "已清除本机配置和密钥。")

    outputs = [*models, *editor, status, note]
    ui.load(restore_profile, outputs=outputs, **events)
    edit.input(edit_fields, [directory, edit], editor, **events)
    preset.input(choose_preset, [directory, edit, preset], editor, **events)
    protocol.input(lambda value: gr.update(visible=value == "images"), protocol, size, **events)
    network = dict(queue=False, show_progress="full", show_progress_on=feedback, api_visibility="private")
    test.click(test_connection, [directory, edit, base, key, forget, ids], [ids, feedback], **network)
    apply.click(apply_provider, [*draft, *models], outputs, **network)
    remove.click(remove_provider, [edit, *models], outputs, **events)
    save.click(save_profile, [*draft, *models], note, **events)
    clear.click(clear_profile, outputs=outputs, **events)
    main.input(selections, models, [main, *fields], **events)
    models_tab.select(selections, models, [main, *fields], **events)
    gear.click(lambda opened: (not opened, gr.update(visible=not opened),
                                "⚙ 自定义详细配置" if opened else "⚙ 收起详细配置"),
               expanded, [expanded, panel, gear], **events)
    reset.click(lambda: [providers.INHERIT] * len(ROLES), outputs=details, **events)
    gr.on([item.change for item in details], summary, details, status, **events)
    return models


def build():
    with gr.Blocks(title="Figure Studio · 科研绘图", analytics_enabled=False) as ui:
        items = gr.State({})
        gr.HTML('<header id="mast"><div><h1>Figure <b>Studio</b></h1>'
                '<span>科研绘图工作台　 /　 PaperBanana × CraftEditor</span></div><small>●　本机工作区</small></header>')
        with gr.Tabs(selected="paper", elem_id="workspace", overflow_behavior="wrap") as tabs:
            with gr.Tab("模型选择", id="models", render_children=True) as models_tab:
                with gr.Accordion("本机环境检查", open=False):
                    local_status = gr.Markdown(environment.status())
                    gr.Button("刷新环境状态", size="sm").click(environment.status, outputs=local_status)
                models = model_panel(ui, models_tab)

            with gr.Tab("PaperBanana", id="paper", render_children=True):
                if not environment.references():
                    gr.Markdown("参考图库未安装。请运行 install.bat 补装，或将参考图检索改为关闭。")
                with gr.Accordion("上传 PDF / Word / LaTeX（可选）· 请只上传论文方法部分", open=False):
                    gr.Markdown("上传会用文件的全部可提取文字替换「论文方法」，保留已有图注。TeX 源码包含注释，请先核对。")
                    paper_file = gr.File(label="论文方法文件 · .pdf / .docx / .tex", file_types=[".pdf", ".docx", ".tex"],
                                         type="filepath", height=105)
                    extract_status = gr.Markdown()
                with gr.Row():
                    with gr.Column(scale=6, min_width=290):
                        method = gr.Textbox(label="论文方法 · 可编辑", lines=10, max_lines=30, interactive=True,
                                            placeholder="直接粘贴方法正文，或在上方上传仅含方法部分的文件。")
                    with gr.Column(scale=5, min_width=290):
                        caption = gr.Textbox(label="图注或绘图目标 · 可编辑", lines=5, max_lines=30, interactive=True,
                                             placeholder="直接输入图注或描述希望画出的内容，也可以根据方法自动生成后再修改。")
                        with gr.Row():
                            language = gr.Dropdown(["中文", "英文", "与方法正文一致"], value="中文",
                                                   label="图注语言", min_width=120)
                            caption_btn = gr.Button("根据方法生成图注", min_width=145)
                        gr.Markdown("自动生成会替换上方图注。生成候选图时使用两个输入框中的当前文字。")
                with gr.Row():
                    with gr.Column(scale=5, min_width=320):
                        with gr.Row():
                            count = gr.Number(label="候选图数量", value=1, minimum=1, precision=0, min_width=110)
                            rounds = gr.Number(label="Critic 最多轮数", value=3, minimum=0, precision=0, min_width=110)
                            ratio = gr.Dropdown(["16:9", "21:9", "4:3", "3:2", "1:1", "3:4", "9:16"],
                                                value="16:9", label="宽高比", min_width=110)
                        with gr.Row():
                            size = gr.Dropdown(["1-3cm", "4-6cm", "7-9cm", "10-13cm", "14-17cm"],
                                               value="7-9cm", label="目标图宽", min_width=140)
                            retrieval = gr.Dropdown([("关闭", "none"), ("随机参考", "random"), ("自动检索（长输入）", "auto")],
                                                    value="auto", label="参考图检索", min_width=140)
                        start = gr.Button("生成候选图", variant="primary")
                    with gr.Column(scale=6, min_width=320):
                        gallery = gr.Gallery(label="候选图 · 点击预览并选中", columns=2, height=340, interactive=False,
                                             object_fit="contain", buttons=["download", "fullscreen"])
                        with gr.Row():
                            history = gr.Dropdown(choices=jobs.history(), label="或打开历史结果", scale=4,
                                                  value=None, interactive=True, min_width=170)
                            load = gr.Button("载入预览", min_width=86)
                        next_page = gr.Button("前往 CraftEditor →")
                        log = gr.Textbox(label="生成状态", value="可生成新图或载入历史结果。选图后切换页面不会自动转换。",
                                         lines=3, max_lines=7, interactive=False, elem_classes="task-log")

            with gr.Tab("CraftEditor", id="editor", render_children=True):
                if environment.missing_editor():
                    gr.Markdown(environment.status())
                with gr.Row():
                    with gr.Column(scale=5, min_width=320):
                        standalone = gr.Checkbox(label="单独转换我上传的图片", value=False)
                        selection = gr.Dropdown(choices=[], value=None, label="已选候选图", interactive=True)
                        source = gr.Image(label="待转换的候选图", visible=False, height=190, interactive=False,
                                          buttons=["fullscreen"])
                        upload = gr.Image(type="pil", label="上传位图", sources=["upload"], visible=False, height=220)
                        context = gr.Checkbox(value=True, label="传入选中图片的绘图说明和语义清单")
                        correct = gr.Checkbox(value=False, label="转换后核查文字与箭头")
                        sam_only = gr.Checkbox(value=False, label="跳过 AI 图片清理，直接用原图分割")
                        iters = gr.Slider(1, 10, value=3, step=1, label="SVG 最多修订轮数")
                        submit = gr.Button("开始转换 SVG", variant="primary")
                    with gr.Column(scale=6, min_width=320):
                        preview = gr.Image(label="转换预览", height=320, interactive=False, buttons=["download", "fullscreen"])
                        download = gr.File(label="下载可编辑 SVG", interactive=False)
                        editor_log = gr.Textbox(label="转换状态", value="从 PaperBanana 选图或上传位图，点击开始转换后才会运行。",
                                                lines=3, max_lines=7, interactive=False, elem_classes="task-log")

        paper_file.upload(read_paper, paper_file, [method, extract_status],
                          api_visibility="private", show_progress_on=extract_status)
        paper_file.clear(lambda: "已移除文件，保留当前方法和图注。", outputs=extract_status,
                         api_visibility="private")
        caption_btn.click(make_caption, [method, language, *models], caption,
                          api_visibility="private", show_progress_on=caption)
        next_page.click(to_editor, [items, selection], [tabs, standalone], queue=False, api_visibility="private")
        gr.on([selection.change, standalone.change], show_source, [items, selection, standalone], source,
              queue=False, api_visibility="private", show_progress="hidden")
        standalone.change(lambda enabled: [gr.update(visible=enabled)] + [gr.update(visible=not enabled) for _ in range(3)],
                          standalone, [upload, selection, context, correct], queue=False)
        outputs = [items, gallery, selection, log, history, preview, download]
        job_opts = dict(concurrency_id="studio", concurrency_limit=1, api_visibility="private")
        start.click(generate, [method, caption, ratio, count, rounds, retrieval, size, *models], outputs, show_progress_on=log, **job_opts)
        load.click(restore, history, outputs, show_progress_on=log, **job_opts)
        gallery.select(select, items, selection, queue=False, api_visibility="private")
        submit.click(convert, [items, selection, upload, standalone, sam_only, correct, context, iters, *models],
                     [editor_log, preview, download], show_progress_on=editor_log, **job_opts)
    return ui


def find_codex():
    if os.name == "nt" and not shutil.which("codex") and not os.getenv("FIGURE_CODEX_PATH"):
        try:
            location = subprocess.check_output(
                ["powershell.exe", "-NoProfile", "-Command",
                 "(Get-AppxPackage -Name OpenAI.Codex | Select-Object -First 1).InstallLocation"],
                text=True, stderr=subprocess.DEVNULL, timeout=8).strip()
            if location:
                binary = os.path.join(location, "app", "resources", "codex.exe")
                if os.path.isfile(binary):
                    os.environ["FIGURE_CODEX_PATH"] = binary
        except (OSError, subprocess.SubprocessError):
            pass


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--port", type=int)
    args = parser.parse_args()
    find_codex()
    build().launch(server_name="127.0.0.1", server_port=args.port, inbrowser=not args.no_browser,
                   share=False, run_history=False, footer_links=[], enable_monitoring=False,
                   theme=gr.themes.Soft(primary_hue="teal", neutral_hue="slate", font=["Segoe UI", "Microsoft YaHei", "sans-serif"]),
                   css=CSS)
