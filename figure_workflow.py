"""Local job management. Generation and conversion are separate process launches."""
from collections import deque
from datetime import datetime
import json
import os
from pathlib import Path
import subprocess
from uuid import uuid4

from figure_handoff import Handoff, export_candidate, write_json
from figure_models import GROUPS, ROLES, DEFAULT_MODEL

ROOT = Path(__file__).resolve().parent
PAPER = ROOT / "PaperBanana" / ".venv" / "Scripts" / "python.exe"
EDITOR = ROOT / ".crafteditor" / "editor-venv" / "Scripts" / "python.exe"
OUTPUT = ROOT / "crafteditor-results"
STUDIO = OUTPUT / "studio"


def model_fields(mode, *fields):
    """Use only the visible backend's value. Empty overrides inherit at call time."""
    if len(fields) % 3:
        raise ValueError("模型配置不完整")
    for choice, codex, api in zip(fields[::3], fields[1::3], fields[2::3]):
        backend = choice if mode == "mixed" else mode
        model = codex if backend == "codex" else api
        yield backend, (model or "").strip()


def settings(mode, base, key, protocol, size, *fields):
    if len(fields) != 3 * (len(GROUPS) + len(ROLES)):
        raise ValueError("模型配置不完整")
    groups, routes = {}, {}
    for name, (backend, model) in zip((*GROUPS, *ROLES), model_fields(mode, *fields)):
        if name in GROUPS:
            target = groups
        elif model:
            target = routes
        else:
            continue
        target[name] = {"backend": backend}
        if backend == "codex":
            target[name]["codex_model"] = model or DEFAULT_MODEL
        else:
            target[name]["model"] = model
    config = {"mode": mode, "groups": groups, "routes": routes,
              "api": {"base_url": base.strip(), "image_protocol": protocol, "size": size.strip()}}
    return config, key.strip()


def history():
    roots = (OUTPUT, ROOT / "PaperBanana" / "results")
    entries = [p for root in roots for p in root.rglob("results.json") if p.is_file()]
    return [p.relative_to(ROOT).as_posix() for p in sorted(entries, key=lambda p: p.stat().st_mtime, reverse=True)]


def new_job(stage, config):
    job = STUDIO / (datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + stage + "-" + uuid4().hex[:6])
    job.mkdir(parents=True)
    write_json(job / "models.json", config)
    return job


def prepare_generation(method, caption, ratio, count, rounds, retrieval, size, config):
    if not method.strip() or not caption.strip():
        raise ValueError("请填写论文方法，并输入图注或绘图目标。")
    if int(count) < 1 or int(rounds) < 0:
        raise ValueError("候选图至少 1 张，Critic 轮次至少 0。")
    job = new_job("paper", config)
    (job / "method.txt").write_text(method.strip(), encoding="utf8")
    args = [PAPER, "-B", "-X", "utf8", "-u", ROOT / "run_paperbanana_codex.py",
            "--models", job / "models.json", "--method-file", job / "method.txt", "--caption", caption,
            "--candidates", int(count), "--critic-rounds", int(rounds), "--aspect-ratio", ratio,
            "--retrieval", retrieval, "--figure-size", size, "--output-dir", job / "paperbanana"]
    return job, args


def candidates(results, destination):
    records = json.loads(results.read_text(encoding="utf8"))
    if isinstance(records, dict):
        records = [records]
    items = {}
    for index, row in enumerate(records):
        number = int(row.get("candidate_id", index)) + 1
        path = export_candidate(results, number, destination / f"candidate-{number}")
        items[f"候选图 {number}"] = path
    if not items:
        raise ValueError("这份记录没有候选图。")
    return items


def restore(name):
    if name not in history():
        raise ValueError("请先选择已有的 PaperBanana 记录。")
    return candidates(ROOT / name, new_job("preview", {}) / "handoff")


def prepare_conversion(items, selected, upload, standalone, sam_only, correct, context, iters, config):
    if standalone:
        if upload is None:
            raise ValueError("请先上传要转换的图片。")
    else:
        if not items or selected not in items:
            raise ValueError("请先生成或载入记录，再选择候选图。")
        Handoff.load(items[selected])
    job = new_job("svg", config)
    args = [EDITOR, "-B", "-X", "utf8", "-u", ROOT / "run_crafteditor_codex.py",
            "--models", job / "models.json", "--out-dir", job / "conversion", "--refine-iters", int(iters)]
    if standalone:
        upload.save(job / "input.png")
        args.extend(["--img", job / "input.png"])
    else:
        args.extend(["--handoff", items[selected]])
        if correct:
            args.append("--correct")
        if not context:
            args.append("--no-drawing-context")
    if sam_only:
        args.append("--sam-only")
    return job, args


def execute(job, args, key):
    if not args[0].is_file():
        raise FileNotFoundError(f"未找到运行环境 {args[0]}")
    env = dict(os.environ, GRADIO_ANALYTICS_ENABLED="False", PYTHONUTF8="1")
    # Never forward a saved key to an arbitrary URL typed in the UI.
    if isinstance(key, dict):
        env.pop("FIGURE_API_KEY", None)
        for variable in tuple(env):
            if variable.startswith("FIGURE_PROVIDER_KEY_"):
                env.pop(variable)
        env.update({name: value for name, value in key.items() if name.startswith("FIGURE_PROVIDER_KEY_")})
        secrets = sorted(set(filter(None, key.values())), key=len, reverse=True)
    else:
        env["FIGURE_API_KEY"] = key
        secrets = [key] if key else []
    command = list(map(str, args))
    write_json(job / "command.json", command)
    recent = deque(maxlen=8)
    with (job / "run.log").open("w", encoding="utf8") as log, subprocess.Popen(
            command, env=env, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf8", errors="replace", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
    ) as process:
        for line in process.stdout:
            for secret in secrets:
                line = line.replace(secret, "***")
            log.write(line)
            log.flush()
            if line.strip():
                recent.append(line.strip()[-300:])
                yield "\n".join(recent)
        if process.wait():
            raise RuntimeError(f"{recent[-1] if recent else '任务退出'}\n日志位置 {job / 'run.log'}")


def converted(job):
    base = job / "conversion"
    svg = base / "corrected" / "final.svg"
    if not svg.is_file():
        svg = next(base.glob("*/final.svg"), None)
    if not svg or not svg.with_suffix(".png").is_file():
        raise FileNotFoundError(f"未找到 SVG 或预览，请查看 {job / 'run.log'}")
    return svg.with_suffix(".png"), svg
