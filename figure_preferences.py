"""One per-user Figure Studio profile. Only the server handles the saved key."""
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock

import figure_providers as providers

_profile_lock = Lock()


def profile_path():
    if os.name != "nt" or not os.getenv("LOCALAPPDATA"):
        raise OSError("需要 Windows 用户配置目录。")
    return Path(os.environ["LOCALAPPDATA"]) / "FigureStudio" / "models.dat"


class Blob(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("data", ctypes.c_void_p)]


def _dpapi(data, *, decrypt=False):
    """Use Windows user scope and forbid interactive prompts."""
    crypt = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    op = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    ptr = ctypes.POINTER(Blob)
    op.argtypes = [ptr, ctypes.c_void_p, ptr, ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ptr]
    op.restype = wintypes.BOOL
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    buf = ctypes.create_string_buffer(data)
    source = Blob(len(data), ctypes.addressof(buf))
    result = Blob()
    if not op(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(result)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(result.data, result.size)
    finally:
        kernel.LocalFree(result.data)


def _read():
    try:
        encrypted = profile_path().read_bytes()
    except FileNotFoundError:
        return None
    record = json.loads(_dpapi(encrypted, decrypt=True))
    if not isinstance(record, dict) or record.get("version") not in (1, 2):
        raise ValueError("无法读取配置版本。")
    return record


def load_profile():
    return providers.restore(_read())


def save_profile(directory, default, *values):
    with _profile_lock:
        _write(providers.export(directory, default, values))


def save_provider(uid, provider):
    """Persist one applied provider without committing unrelated page edits."""
    with _profile_lock:
        try:
            directory, default, values = load_profile()
        except (ValueError, KeyError, TypeError, AttributeError):
            raise ValueError("无法读取原配置，未覆盖本机数据。") from None
        if any(other != uid and p.name.casefold() == provider.name.casefold()
               for other, p in directory.items()):
            raise ValueError("本机已有同名服务商，请刷新页面或更换名称。")
        directory[uid] = provider
        default, values = providers.fill_missing(uid, provider, default, values)
        try:
            record = providers.export(directory, default, values)
        except ValueError:
            raise ValueError("已保存的选择仍引用要移除的模型。请先切换并保存模型选择，再编辑服务商。") from None
        _write(record)


def _write(record):
    path = profile_path()
    encrypted = _dpapi(json.dumps(record, ensure_ascii=False).encode("utf-8"))
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = NamedTemporaryFile(dir=path.parent, delete=False)
    try:
        with temp:
            temp.write(encrypted)
        os.replace(temp.name, path)
    finally:
        Path(temp.name).unlink(missing_ok=True)


def clear_form():
    with _profile_lock:
        profile_path().unlink(missing_ok=True)
