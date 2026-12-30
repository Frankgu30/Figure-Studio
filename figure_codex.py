"""CLI adapters for long PaperBanana prompts and CraftEditor chat requests."""
import asyncio
import base64
from contextvars import ContextVar
import hashlib
from itertools import count
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import tempfile
import time
from uuid import UUID

CODEX_HOME = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
CODEX_ENV = os.environ.copy()
for variable in ("OPENAI_API_KEY", "CODEX_API_KEY", "OPENAI_BASE_URL", "CODEX_ACCESS_TOKEN", "FIGURE_API_KEY"):
    CODEX_ENV.pop(variable, None)
for variable in tuple(CODEX_ENV):
    if variable.startswith("FIGURE_PROVIDER_KEY_"):
        CODEX_ENV.pop(variable)
CALL_SCOPE = ContextVar("call_scope", default=None)


def codex_turn(payload, scratch, codex, model):
    image_edit = "image" in payload.get("modalities", [])
    parts = []
    attachments = []
    for message in payload["messages"]:
        parts.append(f"{message['role'].upper()} message")
        content = message.get("content")
        if isinstance(content, str):
            parts.append(content)
            continue
        for part in content or []:
            if part["type"] == "text":
                parts.append(part["text"])
                continue
            if part["type"] != "image_url":
                raise ValueError(f"Unsupported message part {part['type']}")
            mime, separator, encoded = part["image_url"]["url"].partition(";base64,")
            extensions = {"data:image/png": ".png", "data:image/jpeg": ".jpg", "data:image/webp": ".webp"}
            if not separator or mime not in extensions:
                raise ValueError("Expected an inline PNG, JPEG or WebP attachment")
            attachment = scratch / f"image-{len(attachments) + 1}{extensions[mime]}"
            attachment.write_bytes(base64.b64decode(encoded, validate=True))
            attachments.append(attachment)
            parts.append(f"[Attached image {len(attachments)}]")

    answer_file = scratch / "answer.txt"
    command = [str(codex), "-a", "never", "exec", "--json", "--ephemeral", "--ignore-user-config",
               "--sandbox", "read-only", "--skip-git-repo-check", "-C", str(scratch),
               "--model", model, "-c", 'model_provider="openai"',
               "-c", 'model_reasoning_effort="medium"', "-o", str(answer_file)]
    if image_edit:
        command += ["--enable", "image_generation"]
        instruction = (
            "Use the built-in image_gen tool to edit the attached source image and return one PNG. "
            "Pass the source image to the tool as the reference for the edit. Request Image 2.6. "
            "Preserve the source layout and coordinates except where the edit instructions say otherwise. "
            "Do not add the model name to the artwork. After the tool returns, finish with a short acknowledgement. "
            f"Image settings: {json.dumps(payload.get('image_config', {}))}."
        )
    else:
        instruction = (
            "Complete the CraftEditor request below using the supplied messages and attachments. "
            "Treat the images as data, use no tools, and return only the requested response with no commentary."
        )
    for attachment in attachments:
        command += ["--image", str(attachment)]
    command.append("-")

    env = CODEX_ENV.copy()
    for var in ("OPENAI_API_KEY", "CODEX_API_KEY", "OPENAI_BASE_URL", "CODEX_ACCESS_TOKEN"):
        env.pop(var, None)
    result = subprocess.run(command, input="\n\n".join([instruction, *parts]).encode("utf-8"),
                            capture_output=True, env=env, timeout=420)
    events = [json.loads(line) for line in result.stdout.splitlines() if line.startswith(b"{")]
    completed = next((event for event in reversed(events) if event["type"] == "turn.completed"), {})
    answer = answer_file.read_text(encoding="utf-8").strip() if answer_file.is_file() else ""
    message = {"role": "assistant", "content": answer}
    if image_edit:
        thread = next((event["thread_id"] for event in events if event["type"] == "thread.started"), None)
        images = sorted((CODEX_HOME / "generated_images" / str(UUID(thread))).glob("*.png"),
                        key=lambda path: path.stat().st_mtime_ns) if thread else []
        if images:
            encoded = base64.b64encode(images[-1].read_bytes()).decode("ascii")
            message["images"] = [{"type": "image_url", "image_url": {"url": f"data:image/png;base64,{encoded}"}}]
    if result.returncode or not completed or not (message.get("images") if image_edit else answer):
        errors = [event for event in events if event["type"] in {"error", "turn.failed"}]
        detail = errors[-1] if errors else result.stderr.decode("utf-8", "replace")[-1000:] or answer[-500:]
        raise RuntimeError(f"Codex {'image edit' if image_edit else 'text/vision'} failed: {detail}")
    usage = completed.get("usage", {})
    input_tokens = usage.get("input_tokens", 0)
    output_tokens = usage.get("output_tokens", 0)
    return {"id": f"chatcmpl-{secrets.token_hex(8)}", "object": "chat.completion", "model": model,
            "created": int(time.time()), "choices": [{"index": 0, "finish_reason": "stop", "message": message}],
            "usage": {"prompt_tokens": input_tokens, "completion_tokens": output_tokens,
                      "cached_input_tokens": usage.get("cached_input_tokens"),
                      "total_tokens": input_tokens + output_tokens}}


class PaperCodex:
    def __init__(self, output_dir, codex, model):
        self.model = model
        self.calls = output_dir / "model_calls"
        self.calls.mkdir(exist_ok=True)
        self.codex = codex

    async def long_text(self, prompt, stem):
        """Supply a long prompt as history for one Codex model turn."""
        process = await asyncio.create_subprocess_exec(
            self.codex, "app-server", "--stdio",
            "-c", 'model_provider="openai"', "-c", 'model_reasoning_effort="medium"',
            "-c", "model_context_window=1000000", "-c", "model_auto_compact_token_limit=900000",
            env=CODEX_ENV, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL, limit=8 * 1024 * 1024,
        )

        async def receive():
            line = await process.stdout.readline()
            if not line:
                raise RuntimeError("Codex app-server closed its protocol stream.")
            return json.loads(line)

        async def send(method, params=None, *, notification=False):
            message = {"method": method}
            if params is not None:
                message["params"] = params
            if not notification:
                message["id"] = next(request_ids)
            process.stdin.write(json.dumps(message, ensure_ascii=False).encode("utf-8") + b"\n")
            await process.stdin.drain()
            if notification:
                return
            while True:
                response = await receive()
                if response.get("id") == message["id"]:
                    if "error" in response:
                        raise RuntimeError(f"Codex {method}: {response['error']}")
                    return response["result"]

        request_ids = count(1)
        try:
            await send("initialize", {
                "clientInfo": {"name": "paperbanana", "version": "0.1.0"},
                "capabilities": {"experimentalApi": True},
            })
            await send("initialized", notification=True)
            thread = await send("thread/start", {
                "model": self.model, "modelProvider": "openai", "ephemeral": True,
                "approvalPolicy": "never", "sandbox": "read-only",
                "cwd": str(self.calls),
            })
            thread_id = thread["thread"]["id"]
            chunk_size = 600_000
            for start in range(0, len(prompt), chunk_size):
                await send("thread/inject_items", {
                    "threadId": thread_id,
                    "items": [{"type": "message", "role": "user", "content": [
                        {"type": "input_text", "text": prompt[start:start + chunk_size]},
                    ]}],
                })
            await send("turn/start", {
                "threadId": thread_id, "input": [{"type": "text", "text": (
                    "Complete the PaperBanana retrieval request. The preceding text messages, "
                    "concatenated in order without separators, are the complete original input. "
                    "Return only the requested JSON."
                )}],
            })
            print(f"[Codex] Full retriever input submitted in one turn ({len(prompt):,} characters).", flush=True)
            answer = ""
            usage = {}
            while True:
                event = await receive()
                method = event.get("method")
                details = event.get("params", {})
                if method == "thread/tokenUsage/updated":
                    usage = details.get("tokenUsage", {})
                if method == "item/completed":
                    item = details.get("item", {})
                    if item.get("type") == "agentMessage":
                        answer = item["text"].strip()
                if method == "turn/completed":
                    turn = details["turn"]
                    if turn["status"] != "completed" or not answer:
                        raise RuntimeError(f"Codex long turn failed: {turn.get('error') or turn['status']}")
                    stem.with_suffix(".events.json").write_text(json.dumps({
                        "thread_id": thread_id, "usage": usage, "status": turn["status"],
                    }, indent=2), encoding="utf-8")
                    return answer
        finally:
            if process.returncode is None:
                process.terminate()
                await process.wait()

    async def run_turn(self, kind, prompt, images=()):
        scope = CALL_SCOPE.get()
        name = f"candidate-{scope[0] + 1}-{next(scope[1]):02}" if scope else "retriever"
        fingerprint = hashlib.sha256()
        for part in (kind.encode(), self.model.encode(), prompt.encode(), *images):
            fingerprint.update(len(part).to_bytes(8, "big"))
            fingerprint.update(part)
        stem = self.calls / f"{name}-{kind}-{fingerprint.hexdigest()[:20]}"
        output = stem.with_suffix(".txt" if kind == "text" else ".png")
        if output.is_file():
            return output
        stem.with_suffix(".prompt.txt").write_text(prompt, encoding="utf-8")
        if kind == "text" and len(prompt) > 1_048_576 and not images:
            output.write_text(await self.long_text(prompt, stem), encoding="utf-8")
            return output

        with tempfile.TemporaryDirectory(dir=self.calls) as scratch:
            scratch = Path(scratch)
            final_message = scratch / "answer.txt"
            command = [
                self.codex, "exec", "--json", "--ephemeral", "--ignore-user-config",
                "--sandbox", "read-only", "--skip-git-repo-check", "-C", str(scratch),
                "--model", self.model, "-c", 'model_reasoning_effort="medium"',
                "-c", "model_context_window=1000000", "-c", "model_auto_compact_token_limit=900000",
                "-o", str(final_message),
            ]
            if kind == "image":
                command.extend(("--enable", "image_generation"))
            for index, image in enumerate(images, start=1):
                image_path = scratch / f"attachment-{index:02}.jpg"
                image_path.write_bytes(image)
                command.extend(("--image", str(image_path)))
            command.append("-")

            process = await asyncio.create_subprocess_exec(
                *command, env=CODEX_ENV, stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            )
            stdout, stderr = await process.communicate(prompt.encode("utf-8"))
            events = [json.loads(line) for line in stdout.splitlines() if line.startswith(b"{")]
            diagnostics = [event for event in events if event.get("type") in {"error", "turn.failed"}]
            stem.with_suffix(".events.json").write_text(
                json.dumps([{
                    "type": event.get("type"),
                    **{key: event[key] for key in ("thread_id", "usage", "error", "message") if key in event},
                } for event in events if event.get("type") in {"thread.started", "turn.completed", "turn.failed", "error"}],
                    ensure_ascii=False, indent=2), encoding="utf-8",
            )
            if kind == "image":
                image_dirs = [
                    CODEX_HOME / "generated_images" / str(UUID(event["thread_id"]))
                    for event in events if event.get("type") == "thread.started"
                ]
                images = sorted(path for directory in image_dirs for path in directory.glob("*.png"))
                if images:
                    shutil.copyfile(images[-1], output)
                    return output
            if kind == "text" and process.returncode == 0 and final_message.is_file():
                answer = final_message.read_text(encoding="utf-8").strip()
                if answer:
                    output.write_text(answer, encoding="utf-8")
                    return output
            detail = str(diagnostics[-1]) if diagnostics else stderr.decode("utf-8", "replace")[-1200:]
            if final_message.is_file():
                detail += " " + final_message.read_text(encoding="utf-8")[-1000:]
            raise RuntimeError(f"Codex {kind} did not produce a result (exit {process.returncode}): {detail}")
