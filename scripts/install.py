"""Manage only the project-local environments. Run via install.bat."""
import argparse
import json
import os
import shutil
import subprocess
import sys

from figure_environment import ROOT, SOURCES, ENVS, interpreter
from scripts.check_env import probe, report
from scripts.download import dataset, source, weights, WORK


class ConsoleLog:
    def __init__(self, console, log):
        self.console, self.log = console, log

    def write(self, text):
        self.log.write(text)
        self.log.flush()
        return self.console.write(text)

    def flush(self):
        self.console.flush()


def run(command):
    with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          encoding="utf8", errors="replace") as process:
        for line in process.stdout:
            if not line.startswith("WARN Skipping file"):
                print(line, end="")
        if process.wait():
            raise subprocess.CalledProcessError(process.returncode, command)


def install_packages(name, china, refresh):
    uv = os.environ["STUDIO_UV"]
    py = interpreter(name)
    req = ROOT / "requirements" / (name + ".txt")
    if not py.exists():
        if ENVS[name].exists() and any(ENVS[name].iterdir()):
            raise ValueError(f"环境不完整，请备份并移走 {ENVS[name]} 后重试。")
        run([uv, "venv", "--python", sys.executable, ENVS[name]])
    else:
        subprocess.run([py, "-c", "import sys; assert sys.version_info[:2]==(3,12) and sys.maxsize>2**32, 'Requires x64 Python 3.12'"], check=True)
        if not refresh:
            packages = json.loads(subprocess.check_output([uv, "pip", "list", "--python", py, "--format", "json"]))
            installed = {p["name"].lower().replace("_", "-") + "==" + p["version"] for p in packages}
            local = name == "paperbanana" or any(
                os.path.normcase(p.get("editable_project_location") or "") == os.path.normcase(SOURCES[name])
                for p in packages)
            if local and set(req.read_text().splitlines()) <= installed:
                print("依赖版本一致，跳过下载。")
                run([uv, "pip", "check", "--python", py])
                return
    index = "https://pypi.tuna.tsinghua.edu.cn/simple" if china else "https://pypi.org/simple"
    base = [uv, "pip", "install", "--python", py, "--default-index", index]
    if refresh:
        base.append("--refresh")
    if name == "sam3":
        torch = [line for line in req.read_text().splitlines() if line.startswith(("torch==", "torchvision=="))]
        run([uv, "pip", "install", "--python", py, "--no-deps", "--default-index",
             "https://download.pytorch.org/whl/cu128", *torch])
    # All transitive dependencies are pinned. Keep the CUDA wheels from the dedicated index.
    cmd = base + ["--no-deps", "-r", req]
    if name != "paperbanana":
        cmd.extend(["-e", SOURCES[name]])
    run(cmd)
    run([uv, "pip", "check", "--python", py])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["paper", "editor", "full", "repair", "update", "weights", "check"])
    parser.add_argument("--source", choices=["official", "china"], default="official")
    parser.add_argument("--skip-data", action="store_true")
    parser.add_argument("--skip-weights", action="store_true")
    parser.add_argument("--weight-file")
    args = parser.parse_args()
    WORK.mkdir(exist_ok=True)
    if args.mode == "check":
        return 0 if report() else 1
    if args.mode == "weights":
        weights(args.weight_file)
        return 0
    if sys.version_info[:2] != (3, 12) or sys.maxsize <= 2**32:
        raise RuntimeError("需要 64 位 Python 3.12")
    china = args.source == "china"
    editor = args.mode in ("full", "editor") or (args.mode in ("repair", "update") and any(
        SOURCES[n].exists() or ENVS[n].exists() for n in ("crafteditor", "sam3")))
    partial = False
    if editor:
        print("SVG 使用 PyTorch 2.9.1 / CUDA 12.8。安装后将实际运行 GPU 检查。")
        if not shutil.which("nvidia-smi"):
            print("[!] 未发现 nvidia-smi，请确认已安装 NVIDIA 驱动。")
    for name in (["paperbanana", "crafteditor", "sam3"] if editor else ["paperbanana"]):
        if args.mode == "editor" and name == "paperbanana" and interpreter(name).exists():
            continue
        print(f"\n--- {name} ---")
        source(name)
        install_packages(name, china, args.mode == "update")
        if not probe(name):
            raise RuntimeError(f"{name} 验证失败，请检查上方报错。")
        if name == "paperbanana":
            print("基础环境可用。双击 start.bat 后在「模型选择」中配置 API 或 Codex。")
            if not args.skip_data:
                try:
                    dataset(china)
                except (ValueError, OSError, subprocess.SubprocessError) as exc:
                    print(f"[!] 参考图库安装失败，可关闭参考图检索后使用。运行选项 4 重试。{exc}")
                    partial = True
    if editor:
        if not probe("sam3", gpu=True):
            print("CUDA 未就绪，请检查 NVIDIA 显卡与驱动。PaperBanana 仍可用。")
            partial = True
        if not args.skip_weights:
            weights(args.weight_file)
    print("部分组件待修复，详见上方提示。" if partial else "安装流程结束。可双击 check.bat 查看环境状态。")
    return 1 if partial else 0


if __name__ == "__main__":
    if os.getenv("STUDIO_LOG"):
        sys.stdout = ConsoleLog(sys.stdout, open(os.environ["STUDIO_LOG"], "a", encoding="utf8"))
    try:
        sys.exit(main())
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f"[!] {exc}\n请检查网络、剩余磁盘空间和安装日志后重试，已完成的下载会复用。")
        sys.exit(1)
