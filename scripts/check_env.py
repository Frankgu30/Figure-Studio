"""Run isolated probes without using credentials or starting a model server."""
import os
import shutil
import subprocess

from figure_environment import ENTRY, SOURCES, WEIGHT, interpreter
from scripts.download import VERSIONS, WORK, data_valid, matches

PROBES = {
    "paperbanana": "import figure_studio, run_paperbanana_codex, pyarrow, pypdf",
    "crafteditor": "import resvg_py, cv2, run_crafteditor_codex; from crafter.editor import pipeline",
    "sam3": "import flask, torch, torchvision, triton; from sam3.model_builder import build_sam3_image_model",
}


def probe(name, gpu=False):
    if not interpreter(name).exists() or not (SOURCES[name] / ENTRY[name]).exists():
        print(f"[-] {name} 未安装或文件缺失")
        return False
    code = "import sys; assert sys.version_info[:2]==(3,12) and sys.maxsize>2**32; " + PROBES[name]
    if name == "paperbanana" and not (interpreter(name).parents[1] / "Lib/site-packages/pypdf/__init__.py").exists():
        editor = interpreter("crafteditor")
        if editor.exists() and subprocess.run([editor, "-B", "-c", "import pypdf"]).returncode == 0:
            print("旧版 PDF 解析使用 CraftEditor，运行 install.bat 选 4 可补装独立解析组件。")
            code = code.removesuffix(", pypdf")
    if gpu:
        code += ("; assert torch.cuda.is_available(), 'CUDA 不可用，请检查 NVIDIA 驱动'; "
                 "print(torch.cuda.get_device_name(), torch.version.cuda); torch.ones(1, device='cuda').sum().item()")
    try:
        result = subprocess.run([interpreter(name), "-B", "-X", "utf8", "-c", code],
                                capture_output=True, encoding="utf8", errors="replace", timeout=180,
                                env=dict(os.environ, GRADIO_ANALYTICS_ENABLED="False", PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK="True"))
    except (OSError, subprocess.TimeoutExpired) as exc:
        print(f"[!] {name} {exc}")
        return False
    if result.returncode:
        print(f"[!] {name} 检查失败", result.stderr[-900:])
        return False
    print(f"[OK] {name} · Python 3.12", result.stdout.strip().splitlines()[-1:] if gpu else "")
    return True


def report():
    print("Figure Studio · 环境检查")
    print("uv", shutil.which("uv", path=str(WORK)) or shutil.which("uv") or "未在 PATH 找到，安装时自动检测")
    ok = probe("paperbanana")
    print("[OK] 参考图库" if data_valid() else "[!] 缺少完整参考图库，可先关闭检索")
    editor = probe("crafteditor")
    sam = probe("sam3", gpu=True)
    weight = matches(WEIGHT, VERSIONS["checkpoint"])
    print("[OK] sam3.pt" if weight else "[!] 权重缺失或校验不符，请运行 install.bat 选 6")
    print("Codex CLI 已找到（登录需另行确认）" if shutil.which("codex") or os.getenv("FIGURE_CODEX_PATH")
          else "未在 PATH 找到 Codex CLI，可使用 API 或已安装的 Codex 桌面端。")
    print("基础环境", "正常" if ok else "需修复", " | SVG 环境", "正常" if editor and sam and weight else "待配置")
    return ok and (not any(SOURCES[n].exists() or interpreter(n).exists() for n in ("crafteditor", "sam3"))
                   or (editor and sam and weight))
