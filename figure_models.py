"""Per-task routing shared by the two independent runners. Secrets live in env only."""
from __future__ import annotations

import base64
from dataclasses import dataclass, field
import io
import json
import os
from pathlib import Path
import shutil
from urllib.parse import urlsplit

DEFAULT_MODEL = "gpt-6.3-astra"
DEFAULT_BASE = "https://api.openai.com/v1"
ROLES = ("text", "vision", "generate", "edit", "svg", "correct")
GROUPS = {"light": "轻量文本模型", "visual": "视觉理解模型",
          "reasoning": "高级推理模型", "image": "图像生成模型"}
# A legacy override can span several stages with different defaults.
STAGES = {
    # stage: (default group, detailed override)
    "text": ("light", "text"),
    "plan_text": ("reasoning", "text"),
    "plan_vision": ("reasoning", "vision"),
    "vision": ("visual", "vision"),
    "generate": ("image", "generate"),
    "edit": ("image", "edit"),
    "analysis": ("visual", "svg"),
    "svg": ("reasoning", "svg"),
    "correct": ("reasoning", "correct"),
}
IMAGES = {"generate", "edit"}


def validated_base(value):
    base = value.strip().rstrip("/")
    parsed = urlsplit(base)
    if (not parsed.hostname or parsed.scheme not in ("http", "https")
            or parsed.username or parsed.password or parsed.query or parsed.fragment):
        raise ValueError("API Base URL 应包含协议及版本路径，不可包含密钥或查询参数。")
    if parsed.scheme == "http" and parsed.hostname not in ("localhost", "127.0.0.1", "::1"):
        raise ValueError("非本机 API 请使用 HTTPS。")
    return base


def codex_choices():
    """Read only visible CLI model IDs in catalogue order, without starting Codex."""
    home = Path(os.getenv("CODEX_HOME") or Path.home() / ".codex")
    for filename in ("models_cache.json", "models_cache.codex_work_desktop.json"):
        try:
            data = json.loads((home / filename).read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            continue
        models = data.get("models") if isinstance(data, dict) else None
        if not isinstance(models, list):
            continue
        choices = []
        for entry in models:
            if not isinstance(entry, dict) or entry.get("visibility") != "list":
                continue
            slug = entry.get("slug")
            if isinstance(slug, str) and slug.strip() and slug.strip() not in choices:
                choices.append(slug.strip())
        if choices:
            return choices
    return [DEFAULT_MODEL]


@dataclass(frozen=True)
class Route:
    backend: str
    model: str
    base: str = ""
    protocol: str = "chat"
    key: str = field(default="", repr=False)
    size: str = ""

    def identity(self):
        return (self.backend, self.model, self.base, self.protocol, self.size)


class Router:
    """Resolve only roles used by this task. A partial installation is valid."""
    def __init__(self, config=None, codex_model=DEFAULT_MODEL, *, session_key=None):
        self.config = config or {}
        self._session_key = session_key
        self.mode = self.config.get("mode", "codex")
        self.codex_model = self.config.get("codex_model") or codex_model
        self.routes = self.config.get("routes", {})
        self.groups = self.config.get("groups", {})
        if not isinstance(self.groups, dict) or set(self.groups) - GROUPS.keys():
            raise ValueError(f"Unknown model group. Available groups: {tuple(GROUPS)}")
        if self.mode not in ("codex", "api", "mixed"):
            raise ValueError("mode must be codex, api or mixed")
        if not isinstance(self.routes, dict) or set(self.routes) - set(ROLES):
            raise ValueError(f"Unknown model route. Available roles: {ROLES}")
        self._resolved = {}

    @classmethod
    def load(cls, path, codex_model=DEFAULT_MODEL):
        config = json.loads(Path(path).read_text(encoding="utf-8-sig")) if path else {}
        return cls(config, codex_model)

    def route(self, role):
        if role not in STAGES:
            raise ValueError(f"Unknown role: {role}")
        if role not in self._resolved:
            self._resolved[role] = self._resolve(role)
        return self._resolved[role]

    def _resolve(self, role):
        group, detail = STAGES[role]
        opts = {**self.groups.get(group, {}), **self.routes.get(detail, {})}
        backend = opts.get("backend") if self.mode == "mixed" else self.mode
        if backend == "codex":
            binary = self.config.get("codex_path") or os.getenv("FIGURE_CODEX_PATH") or "codex"
            if not shutil.which(binary):
                raise ValueError(f"{role} 需要 Codex CLI，请配置 FIGURE_CODEX_PATH 或改用 API。")
            return Route("codex", opts.get("codex_model") or self.codex_model)
        if backend != "api":
            raise ValueError(f"混合模式请指定 {role} 的 backend (api / codex)")
        api = {**self.config.get("api", {}), **opts}
        base = validated_base(api.get("base_url", DEFAULT_BASE))
        key_env = api.get("key_env", "FIGURE_API_KEY")
        # The UI runs concurrent sessions, so it must never set os.environ for a request.
        if isinstance(self._session_key, dict):
            key = self._session_key.get(key_env, "")
        elif self._session_key is not None:
            key = self._session_key
        else:
            key = os.getenv(key_env, "").strip() if key_env else ""
        if key_env and not key:
            if opts.get("provider"):
                raise ValueError(f"请在服务商管理中为「{opts['provider']}」填写 API Key。")
            raise ValueError(f"{role} 缺少 API Key，请填写密钥或设置 {key_env}。")
        model = (opts.get("model") or api.get("image_model" if role in IMAGES else "chat_model") or "").strip()
        if not model:
            if opts.get("provider"):
                raise ValueError(f"请在服务商管理中为「{opts['provider']}」填写模型 ID。")
            label = GROUPS[group] if group in self.groups else detail
            raise ValueError(f"请设置{label}的 API 模型名。")
        protocol = api.get("image_protocol", "images") if role in IMAGES else "chat"
        if protocol == "none":
            raise ValueError(f"「{opts.get('provider', '当前服务商')}」未启用生图与编辑，请为图像生成模型选择其他服务商。")
        if protocol not in ("chat", "images"):
            raise ValueError("image_protocol must be images or chat")
        return Route("api", model, base, protocol, key, api.get("size", ""))

    def codex(self):
        return shutil.which(self.config.get("codex_path") or os.getenv("FIGURE_CODEX_PATH") or "codex")

    def call(self, role, payload, scratch):
        route = self.route(role)
        if route.backend == "api":
            return api_call(route, role, payload)
        from figure_codex import codex_turn
        return codex_turn(payload, scratch, self.codex(), route.model)


def inline_image(message):
    images = message.get("images") or []
    parts = message.get("content")
    if isinstance(parts, list):
        images = images + parts
    for item in images:
        url = item.get("image_url", {})
        url = url.get("url") if isinstance(url, dict) else url
        if isinstance(url, str) and url.startswith("data:image/") and ";base64," in url:
            return base64.b64decode(url.split(",", 1)[1], validate=True)
    raise ValueError("接口未返回内嵌图片，请选择能返回 base64 图片的模型或切换图片协议。")


def _png(raw):
    from PIL import Image
    with Image.open(io.BytesIO(raw)) as im:
        buf = io.BytesIO()
        im.convert("RGBA" if "A" in im.getbands() else "RGB").save(buf, format="PNG")
        return buf.getvalue()


def _image_request(route, role, payload):
    user = payload["messages"][-1]
    content = user["content"]
    prompt = content if isinstance(content, str) else "\n".join(
        part["text"] for part in content if part["type"] == "text")
    data = {"model": route.model, "prompt": prompt}
    if urlsplit(route.base).hostname == "generativelanguage.googleapis.com":
        data["response_format"] = "b64_json"
    if route.size:
        data["size"] = route.size
    if role == "edit":
        return "images/edits", {"data": data, "files": {"image": ("image.png", _png(inline_image(user)), "image/png")}}
    return "images/generations", {"json": data}


def api_call(route, role, payload):
    """Return the local gateway's chat envelope for both image and text protocols."""
    import httpx
    headers = {"Authorization": f"Bearer {route.key}"} if route.key else {}
    if route.protocol == "images":
        endpoint, request = _image_request(route, role, payload)
    else:
        endpoint = "chat/completions"
        body = {"messages": payload["messages"], "model": route.model}
        if role in IMAGES:
            body.update(modalities=["image", "text"], image_config=payload.get("image_config", {}))
        request = {"json": body}
    try:
        local = urlsplit(route.base).hostname in ("localhost", "127.0.0.1", "::1")
        response = httpx.post(f"{route.base}/{endpoint}", headers=headers, timeout=420,
                              trust_env=not local, **request)
        response.raise_for_status()
    except httpx.HTTPStatusError as exc:
        raise RuntimeError(f"{role} / {route.model} 请求失败，HTTP {exc.response.status_code} ({endpoint})。"
                           "请检查地址、权限、模型协议和上下文长度。") from None
    except httpx.RequestError as exc:
        raise RuntimeError(f"{role} / {route.model} 连接失败 ({type(exc).__name__})。") from None
    try:
        result = response.json()
        if role in IMAGES:
            if route.protocol == "images":
                raw = base64.b64decode(result["data"][0]["b64_json"], validate=True)
            else:
                raw = inline_image(result["choices"][0]["message"])
            url = "data:image/png;base64," + base64.b64encode(_png(raw)).decode("ascii")
            message = {"role": "assistant", "content": "", "images": [
                {"type": "image_url", "image_url": {"url": url}}]}
        else:
            message = result["choices"][0]["message"]
            if not isinstance(message.get("content"), str) or not message["content"].strip():
                raise ValueError("Empty model reply")
    except (KeyError, IndexError, AttributeError, TypeError, ValueError, OSError) as exc:
        requirement = "base64 图片" if role in IMAGES else "非空文本"
        raise RuntimeError(f"{role} 的 {endpoint} 未返回有效的{requirement} ({type(exc).__name__})。") from None
    return {"id": result.get("id", "local"), "model": route.model, "object": "chat.completion",
            "choices": [{"index": 0, "finish_reason": "stop", "message": message}],
            "usage": result.get("usage") or {}}
