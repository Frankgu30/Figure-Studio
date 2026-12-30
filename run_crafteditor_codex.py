"""Run upstream CraftEditor with configurable model routes and local SAM 3."""

import argparse
import base64
from contextlib import contextmanager, nullcontext
from dataclasses import replace
from datetime import datetime
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Lock, Thread
import time
from urllib.error import URLError
from unittest.mock import patch
from figure_models import DEFAULT_MODEL, Router

from figure_handoff import Handoff, crafteditor_context, drawing_context


ROOT = Path(__file__).resolve().parent
RUNTIME = ROOT / ".crafteditor"
UPSTREAM = RUNTIME / "source" / "Crafter-main"
CHECKPOINT = RUNTIME / "models" / "sam3.pt"
MODEL = DEFAULT_MODEL
LOOPBACK = "127.0.0.1"
logger = logging.getLogger("crafteditor_codex")
SVG_MARKER = "figure-studio/svg"


@contextmanager
def mark_svg_requests():
    """Tag SVG writers only. Upstream also passes the writer's model to its judges."""
    from crafter.editor import composition  # Registers the aliases used in composition.run.
    from harness import compose, refine

    def tagged(call):
        def write_svg(messages, model=None, *args, **kwargs):
            return call(messages, SVG_MARKER, *args, **kwargs)
        return write_svg

    with patch.object(compose, "call_model", tagged(compose.call_model)), \
         patch.object(refine, "call_model", tagged(refine.call_model)):
        yield


def editor_stage(payload):
    if "image" in payload.get("modalities", []):
        return "edit"
    return "svg" if payload.get("model") == SVG_MARKER else "analysis"


@contextmanager
def model_gateway(router, usage_log=None):
    token = secrets.token_urlsafe(24)
    usage_lock = Lock()

    class Handler(BaseHTTPRequestHandler):
        def reply(self, code, payload):
            body = json.dumps(payload).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            if self.path != "/v1/chat/completions":
                self.reply(404, {"error": {"message": "Unknown endpoint"}})
                return
            if not secrets.compare_digest(self.headers.get("Authorization", ""), f"Bearer {token}"):
                self.reply(401, {"error": {"message": "Invalid local session token"}})
                return
            try:
                payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                kind = editor_stage(payload)
                route = router.route(kind)
                logger.info("CraftEditor %s via %s / %s", kind, route.backend, route.model)
                started = time.monotonic()
                with TemporaryDirectory(prefix="gateway-", dir=RUNTIME) as scratch:
                    response = router.call(kind, payload, Path(scratch))
                if usage_log is not None:
                    record = {"kind": kind, "backend": route.backend, "model": response["model"], **response["usage"],
                              "elapsed_s": round(time.monotonic() - started, 2)}
                    try:
                        with usage_lock, usage_log.open("a", encoding="utf-8") as log:
                            log.write(json.dumps(record) + "\n")
                    except OSError as error:
                        logger.warning("Could not record model usage: %s", error)
            except Exception as error:
                logger.error("Model call failed: %s", error)
                self.reply(500, {"error": {"message": str(error)}})
                return
            self.reply(200, response)

    with ThreadingHTTPServer((LOOPBACK, 0), Handler) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://{LOOPBACK}:{server.server_port}/v1", token
        finally:
            server.shutdown()
            thread.join()


@contextmanager
def local_sam3(checkpoint, output):
    from urllib.request import ProxyHandler, build_opener

    if not checkpoint.is_file():
        raise FileNotFoundError(f"SAM 3 checkpoint missing: {checkpoint}. Download facebook/sam3 after access is granted.")
    with socket.socket() as sock:
        sock.bind((LOOPBACK, 0))
        port = sock.getsockname()[1]
    url = f"http://{LOOPBACK}:{port}"
    log_path = output / "sam3.log"
    python = RUNTIME / "sam3-venv" / "Scripts" / "python.exe"
    command = [str(python), "-u", str(ROOT / "run_sam3_local.py"), "--checkpoint", str(checkpoint), "--port", str(port)]
    with log_path.open("w", encoding="utf-8") as log:
        process = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT,
                                   creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            deadline = time.monotonic() + 150
            opener = build_opener(ProxyHandler({}))
            while process.poll() is None and time.monotonic() < deadline:
                try:
                    with opener.open(f"{url}/health", timeout=2) as response:
                        status = json.load(response)
                    if status.get("model_loaded") and status.get("device") == "cuda":
                        logger.info("Local SAM 3 is ready on CUDA at %s", url)
                        break
                except (URLError, OSError) as error:
                    if isinstance(getattr(error, "reason", error), PermissionError):
                        raise RuntimeError("This process cannot connect to local SAM3 over loopback. "
                                           "Run it in a Windows terminal with localhost access.") from error
                    time.sleep(1)
            else:
                raise RuntimeError(f"Local SAM 3 did not start. See {log_path}")
            yield url
        finally:
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=15)


def use_windows_svg_renderer():
    from crafter.editor.approach import iter_svg_fix
    from resvg_py import svg_to_bytes

    def render_svg(svg_path, png_path, width, height):
        try:
            source = Path(svg_path).resolve()
            # Match the browser preview on paper, including transparent regions.
            png = svg_to_bytes(svg_path=str(source), width=width, height=height,
                               resources_dir=str(source.parent), background="white")
            Path(png_path).write_bytes(png)
            return True
        except (OSError, ValueError, RuntimeError) as error:
            logger.warning("SVG rendering failed for %s: %s", svg_path, error)
            return False

    iter_svg_fix.render_svg = render_svg


def probe_codex(image, output):
    from PIL import Image
    from crafter.shared.providers.image_edit import get_default_image_edit
    from crafter.shared.providers.llm import get_default_llm

    encoded = base64.b64encode(image.read_bytes()).decode("ascii")
    with Image.open(image) as source:
        mime = Image.MIME[source.format]
    result = get_default_llm().chat([{"role": "user", "content": [
        {"type": "text", "text": "Describe the main diagram and transcribe one clearly visible label in two sentences."},
        {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{encoded}"}},
    ]}], label="crafteditor_vision_probe")
    (output / "codex-vision.txt").write_text(result.text, encoding="utf-8")
    path = output / "codex-edited.png"
    edited = get_default_image_edit().edit(image, "Remove the text labels and connecting arrows. "
        "Leave the existing icons in their original positions on a plain white background.", path)
    if edited.status != "ok":
        raise RuntimeError(f"Codex image edit probe failed: {edited.error}")
    with Image.open(path) as rendered:
        rendered.verify()
    logger.info("Codex vision and image edit verified. Probe outputs: %s", output)


def run_corrections(svg, output, handoff, router):
    from figure_corrections import correct_svg

    def call(payload):
        with TemporaryDirectory(prefix="codex-audit-", dir=output) as scratch:
            return router.call("correct", payload, Path(scratch))

    output.mkdir(parents=True, exist_ok=True)
    corrected = correct_svg(svg, output, handoff, call)
    logger.info("PaperBanana-audited SVG: %s", corrected)


def conversion_id(handoff, model, sam_only, use_context, *, use_stage_hints=True):
    """Give upstream caches separate keys for different inputs and run settings."""
    digest = hashlib.sha256(handoff.image.read_bytes())
    digest.update(json.dumps([model, sam_only, use_context]).encode("utf-8"))
    if use_context:
        digest.update(drawing_context(handoff).encode("utf-8"))
        if use_stage_hints:
            digest.update(b"semantic-bindings-asset-routing-v1")
            digest.update(json.dumps(handoff.hints, sort_keys=True).encode("utf-8"))
    return f"paperbanana-{digest.hexdigest()[:16]}"


def main():
    # httpx initializes ALL_PROXY even for excluded loopback URLs. The editor
    # environment lacks SOCKS support. Keep the specific HTTP(S) settings.
    if os.getenv("ALL_PROXY", "").lower().startswith("socks") and os.getenv("HTTPS_PROXY"):
        os.environ.pop("ALL_PROXY", None)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--img", type=Path, help="Input raster (required unless --handoff supplies the image)")
    parser.add_argument("--out-dir", type=Path)
    parser.add_argument("--checkpoint", type=Path, default=CHECKPOINT)
    parser.add_argument("--models", type=Path, help="JSON model routing configuration")
    parser.add_argument("--refine-iters", type=int, choices=range(1, 11), default=3)
    parser.add_argument("--model", default=MODEL)
    parser.add_argument("--probe-codex", action="store_true", help="Verify the model gateway using the supplied figure")
    parser.add_argument("--handoff", type=Path, help="PaperBanana handoff.json with raster and drawing context")
    context_options = parser.add_mutually_exclusive_group()
    context_options.add_argument("--no-drawing-context", action="store_true", help="Skip drawing hints during conversion; does not affect --correct")
    context_options.add_argument("--legacy-drawing-context", action="store_true", help="Use the original prose handoff for an A/B comparison")
    parser.add_argument("--correct", action="store_true", help="Correct SVG arrows and text using only PaperBanana's drawing notes")
    parser.add_argument("--correct-svg", type=Path, help="Audit an existing CraftEditor SVG, skipping conversion and SAM3")
    parser.add_argument("--sam-only", action="store_true", help="Use the original raster for SAM3, skipping image cleanup")
    args = parser.parse_args()
    if (args.correct or args.correct_svg or args.no_drawing_context or args.legacy_drawing_context) and not args.handoff:
        parser.error("Drawing context controls, --correct and --correct-svg require --handoff")
    if args.probe_codex and (args.correct or args.correct_svg):
        parser.error("Choose either the Codex probe or the SVG correction workflow")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    handoff = Handoff.load(args.handoff, args.img) if args.handoff else None
    if not handoff and not args.img:
        parser.error("Provide --img or --handoff")
    image = handoff.image if handoff else args.img.resolve(strict=True)
    results = ROOT / "crafteditor-results"
    default_output = (results / "fusion" / datetime.now().strftime("%Y%m%d-%H%M%S-%f")
                      if handoff else results / "paperbanana")
    output = (args.out_dir or default_output).resolve()
    router = Router.load(args.models, args.model)
    routes = {}
    if not args.correct_svg:
        routes["analysis"] = router.route("analysis").identity()
        if not args.probe_codex:
            routes["svg"] = router.route("svg").identity()
        if not args.sam_only or args.probe_codex:
            routes["edit"] = router.route("edit").identity()
    if args.correct or args.correct_svg:
        router.route("correct")
    if not args.probe_codex and not args.correct_svg and not args.checkpoint.is_file():
        parser.error(f"SAM 3 checkpoint missing: {args.checkpoint}")
    output.mkdir(parents=True, exist_ok=True)
    if args.correct_svg:
        run_corrections(args.correct_svg, output / "corrected", handoff, router)
        return
    for name in ("AZURE_OPENAI_ENDPOINT", "RMBG_SERVER_URL"):
        os.environ.pop(name, None)
    # Bypass the proxy for local services, retain it for external model APIs.
    os.environ["NO_PROXY"] = f"{LOOPBACK},localhost," + os.environ.get("NO_PROXY", "")
    os.environ["PYTHONUTF8"] = "1"
    os.environ["CRAFTER_HOME"] = str(UPSTREAM)
    os.environ["CRAFTER_CONFIG"] = str(ROOT / "crafteditor-codex.yaml")
    os.environ["CRAFTER_IMAGE_EDIT_MODEL"] = "codex-imagegen"
    os.environ.setdefault("PADDLE_PDX_CACHE_HOME", str(RUNTIME / "paddle-cache"))
    os.environ.setdefault("PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK", "True")
    with model_gateway(router, output / ("codex_usage.jsonl" if router.mode == "codex" else "model_usage.jsonl")) as (url, token):
        os.environ.update(OPENROUTER_API_BASE=url, OPENROUTER_API_KEY=token, API_ENDPOINT=url, API_KEY=token)
        if args.probe_codex:
            probe_codex(image, output)
            return
        with local_sam3(args.checkpoint.resolve(), output) as sam3_url:
            os.environ["SAM3_SERVER_URL"] = sam3_url
            use_windows_svg_renderer()
            from crafter.editor import pipeline
            from crafter.editor.config import Config

            pipeline._CANONICAL_INPUT_DIR = output / "source"
            config = Config.from_yaml(ROOT / "crafteditor-codex.yaml")
            config = replace(config, composition=replace(config.composition, refine_max_iters=args.refine_iters))
            if args.sam_only:
                config = replace(config, extraction=replace(config.extraction, use_gpt_image2=False))
            use_context = handoff is not None and not args.no_drawing_context
            use_stage_hints = not args.legacy_drawing_context
            img_id = (conversion_id(handoff, [routes, args.refine_iters], args.sam_only, use_context, use_stage_hints=use_stage_hints)
                      if handoff else None)
            context = (crafteditor_context(handoff, use_stage_hints=use_stage_hints) if use_context else nullcontext())
            with mark_svg_requests(), context:
                converted = pipeline.Editor(config).run(image, output, img_id=img_id)
            logger.info("CraftEditor SVG: %s", converted.final_svg)
    if args.correct:
        run_corrections(converted.final_svg, output / "corrected", handoff, router)


if __name__ == "__main__":
    if not sys.flags.utf8_mode:
        raise SystemExit(subprocess.call([sys.executable, "-X", "utf8", *sys.argv]))
    main()
