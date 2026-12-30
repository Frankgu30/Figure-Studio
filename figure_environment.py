"""Lightweight local checks shared by the web UI and Windows installer."""
from pathlib import Path

ROOT = Path(__file__).resolve().parent
RUNTIME = ROOT / ".crafteditor"
SOURCES = {"paperbanana": ROOT / "PaperBanana", "crafteditor": RUNTIME / "source/Crafter-main",
           "sam3": ROOT / "SAM3-upstream"}
ENVS = {"paperbanana": SOURCES["paperbanana"] / ".venv", "crafteditor": RUNTIME / "editor-venv",
        "sam3": RUNTIME / "sam3-venv"}
ENTRY = {"paperbanana": "app.py", "crafteditor": "crafter/editor/pipeline.py", "sam3": "sam3/model_builder.py"}
WEIGHT = RUNTIME / "models/sam3.pt"
DATA = SOURCES["paperbanana"] / "data/PaperBananaBench/diagram"
HF = "https://huggingface.co/facebook/sam3"
MS = "https://www.modelscope.cn/models/facebook/sam3"


def interpreter(name):
    return ENVS[name] / "Scripts/python.exe"


def references():
    return (DATA / "ref.json").is_file() and (DATA / "images").is_dir()


def missing_editor():
    missing = []
    for name, label in (("crafteditor", "CraftEditor"), ("sam3", "SAM3")):
        if not interpreter(name).is_file() or not (SOURCES[name] / ENTRY[name]).is_file():
            missing.append(label + " 环境")
    if not WEIGHT.is_file() or WEIGHT.stat().st_size != 3450062241:
        missing.append("sam3.pt 权重缺失或大小不符")
    return missing


def status():
    missing = missing_editor()
    refs = "参考图库已找到" if references() else "参考图库缺失，请运行 install.bat 补装或关闭参考图检索"
    editor = "SVG 组件已找到" if not missing else "SVG 待配置 · " + "、".join(missing)
    info = f"{refs}　|　{editor}。运行 `check.bat` 可检查依赖、显卡和权重。"
    if missing:
        info += (f"\n\n运行 `install.bat` 补装组件或导入 `sam3.pt`。下载页　"
                 f"[魔搭社区]({MS}) · [Hugging Face]({HF})")
    return info
