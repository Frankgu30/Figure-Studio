"""Named providers and the shared provider/model catalogue for Figure Studio."""
from dataclasses import asdict, dataclass, field
import re
from urllib.parse import urlsplit
from uuid import uuid4

from figure_models import DEFAULT_BASE, DEFAULT_MODEL, GROUPS, ROLES, codex_choices, validated_base

NAMES = (*GROUPS, *ROLES)
FOLLOW = "default"
INHERIT = "inherit"
INITIAL = [FOLLOW] * len(GROUPS) + [INHERIT] * len(ROLES)

# OpenAI-compatible chat and model discovery, with separate image capabilities.
PRESETS = {
    "DeepSeek": ("https://api.deepseek.com", "none"),
    "OpenAI": (DEFAULT_BASE, "images"),
    "Gemini": ("https://generativelanguage.googleapis.com/v1beta/openai", "images"),
    "Groq": ("https://api.groq.com/openai/v1", "none"),
}


def preset_for(base):
    return next((name for name, (url, _) in PRESETS.items() if url == base), "custom")


def credentials(book, uid, base, key, forget):
    base = validated_base(base)
    previous = book.get(uid)
    if forget and key.strip():
        raise ValueError("请取消移除密钥后再填写新密钥。")
    secret = key.strip()
    if not secret and not forget and previous and previous.base == base:
        secret = previous.key
    return base, secret


def discover(book, uid, base, key, forget=False):
    """List models using the same account and exact base URL as generation."""
    import httpx
    base, secret = credentials(book, uid, base, key, forget)
    if not secret:
        raise ValueError("请填写此地址的 API Key，再测试连接或获取模型。")
    if not secret.isascii() or not secret.isprintable() or " " in secret:
        raise ValueError("API Key 格式不正确，请检查空格、换行及多余字符。")
    local = urlsplit(base).hostname in ("localhost", "127.0.0.1", "::1")
    try:
        response = httpx.get(base + "/models", headers={"Authorization": "Bearer " + secret},
                             follow_redirects=False, timeout=12, trust_env=not local)
        response.raise_for_status()
        data = response.json()
    except httpx.HTTPStatusError as exc:
        code = exc.response.status_code
        hint = {401: "请检查 API Key。", 403: "请检查密钥权限和服务可用地区。",
                404: "请核对 Base URL，或手动填写模型 ID。", 429: "请求受限，请稍后重试。"}.get(code)
        if 300 <= code < 400:
            hint = "未跟随重定向，请填写最终的 Base URL。"
        raise ValueError(f"获取模型失败（HTTP {code}）。" + (hint or "请检查服务商和接口地址。")) from None
    except httpx.TimeoutException:
        raise ValueError("连接超时，请检查网络和服务地址后重试。") from None
    except (httpx.HTTPError, httpx.InvalidURL):
        raise ValueError("连接失败，请检查网络、代理和 Base URL。") from None
    except ValueError:
        raise ValueError("模型列表接口未返回 JSON，请检查 Base URL 或手动填写模型 ID。") from None

    rows = data.get("data") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        raise ValueError("未识别模型列表，请检查服务地址或手动填写模型 ID。")
    gemini = preset_for(base) == "Gemini"
    models = []
    for row in rows:
        model = row.get("id") if isinstance(row, dict) else None
        if not isinstance(model, str) or secret in model or not model.isprintable():
            continue
        if gemini:
            model = model.removeprefix("models/")
        if model.strip() and "," not in model and "，" not in model:
            models.append(model.strip())
    if not models:
        raise ValueError("没有获取到模型，请检查列表读取权限，或手动填写模型 ID。")
    return ids(models)


@dataclass(frozen=True)
class Provider:
    name: str
    kind: str
    models: tuple = ()
    base: str = ""
    key: str = field(default="", repr=False)
    remember: bool = True
    protocol: str = "images"
    size: str = ""

    def for_disk(self):
        data = asdict(self)
        if not self.remember:
            data["key"] = ""
        return data


def ids(values):
    return tuple(dict.fromkeys(value.strip() for value in values if value and value.strip()))


def parse_models(text):
    return ids(re.split(r"[,，\r\n]+", text))


def initial():
    choices = codex_choices()
    model = DEFAULT_MODEL if DEFAULT_MODEL in choices else choices[0]
    return {"local": Provider("Codex", "codex")}, "local:" + model, INITIAL.copy()


def update_provider(providers, selected, name, kind, models, base, key, remember, protocol, size, forget):
    name = name.strip()
    if not name or len(name) > 60 or "\n" in name:
        raise ValueError("请填写 1 至 60 字的服务商名称。")
    if any(p.name.casefold() == name.casefold() for uid, p in providers.items() if uid != selected):
        raise ValueError("服务商名称已使用，请换一个名称。")
    if selected != "new" and selected not in providers:
        raise ValueError("服务商已变更，请重新选择。")
    previous = providers.get(selected)
    if previous and previous.kind != kind:
        raise ValueError("如需更换类型，请新增服务商。")
    model_ids = parse_models(models)
    if kind == "codex":
        provider = Provider(name, kind, model_ids)
    elif kind == "api":
        base, secret = credentials(providers, selected, base, key, forget)
        if protocol not in ("chat", "images", "none"):
            raise ValueError("请选择图片协议。")
        if not model_ids:
            model_ids = discover(providers, selected, base, secret, forget)
        provider = Provider(name, kind, model_ids, base, secret, remember, protocol, size.strip())
    else:
        raise ValueError("请选择服务商类型。")
    uid = uuid4().hex if selected == "new" else selected
    return {**providers, uid: provider}, uid


def fill_missing(uid, provider, default, values):
    """Fill unconfigured model IDs imported from a legacy API profile."""
    def fill(pick):
        return uid + ":" + provider.models[0] if pick == uid + ":" and provider.models else pick
    return fill(default), [fill(value) for value in values]


def catalogue(providers):
    local = codex_choices()
    result = {}
    for uid, provider in providers.items():
        choices = ids([*local, *provider.models]) if provider.kind == "codex" else provider.models
        # An incomplete API configuration can exist after importing a v1 profile.
        for model in choices or ("",):
            result[uid + ":" + model] = f"{provider.name} · {model or '请补充模型 ID'}"
    return result


def check_choices(providers, default, values):
    if len(values) != len(NAMES):
        raise ValueError("模型配置不完整。")
    choices = catalogue(providers)
    if default not in choices:
        raise ValueError("默认模型正在使用该服务商或模型，请先切换默认模型。")
    for name, value in zip(NAMES, values):
        if value != (FOLLOW if name in GROUPS else INHERIT) and value not in choices:
            raise ValueError("该模型仍在四类模型或详细配置中使用，请先切换到其他模型。")
    return choices


def settings(providers, default, *values):
    """Expand model selections into runner-compatible routes, keeping keys separate."""
    check_choices(providers, default, values)
    config = {"mode": "mixed", "groups": {}, "routes": {}}
    keys = {}
    for name, value in zip(NAMES, values):
        if value == INHERIT:
            continue
        uid, model = (default if value == FOLLOW else value).split(":", 1)
        provider = providers[uid]
        opts = {"backend": provider.kind, "provider": provider.name}
        if provider.kind == "api":
            key_env = "FIGURE_PROVIDER_KEY_" + uid
            keys[key_env] = provider.key
            opts.update(model=model, base_url=provider.base, key_env=key_env,
                        image_protocol=provider.protocol, size=provider.size)
        else:
            opts["codex_model"] = model
        config["groups" if name in GROUPS else "routes"][name] = opts
    return config, keys


def export(providers, default, values):
    check_choices(providers, default, values)
    return {"version": 2, "providers": {uid: p.for_disk() for uid, p in providers.items()},
            "default": default, "models": dict(zip(NAMES, values))}


def _legacy(record):
    mode = record["mode"]
    rows = [record["models"][name] for name in NAMES]
    providers = {"local": Provider("Codex", "codex", ids(row[1] for row in rows))}
    choices = []
    for name, (source, cli, api) in zip(NAMES, rows):
        kind = source if mode == "mixed" else mode
        model = ((cli if kind == "codex" else api) or "").strip()
        if not model and name in ROLES:
            choices.append(INHERIT)
        elif kind == "codex":
            choices.append("local:" + (model or DEFAULT_MODEL))
        else:
            choices.append("legacy:" + model)
    api_ids = ids(row[2] for row in rows)
    if mode != "codex" or record["key"] or api_ids or record["base"] != DEFAULT_BASE:
        if "legacy:" in choices:
            api_ids += ("",)
        providers["legacy"] = Provider("原 API", "api", api_ids, validated_base(record["base"]),
                                       record["key"], record["remember"], record["protocol"], record["size"])
    default = choices[0]
    return providers, default, [FOLLOW if i < len(GROUPS) and value == default else value
                                for i, value in enumerate(choices)]


def restore(record):
    if not record:
        return initial()
    if record["version"] == 1:
        providers, default, values = _legacy(record)
    else:
        providers = {}
        for uid, data in record["providers"].items():
            if not re.fullmatch(r"[a-zA-Z0-9]+", uid) or data["kind"] not in ("api", "codex"):
                raise ValueError("服务商配置无效。")
            providers[uid] = Provider(**{**data, "models": tuple(data["models"])})
        default = record["default"]
        values = [record["models"][name] for name in NAMES]
    # Preserve explicitly selected CLI models even if the installation's cache changes.
    choices = catalogue(providers)
    for value in (default, *values):
        if value in (FOLLOW, INHERIT) or value in choices:
            continue
        uid, model = value.split(":", 1)
        if providers[uid].kind == "codex":
            p = providers[uid]
            providers[uid] = Provider(p.name, p.kind, ids([*p.models, model]))
    check_choices(providers, default, values)
    return providers, default, values
