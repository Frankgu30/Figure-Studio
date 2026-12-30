"""Pinned downloads and local SAM3 imports. Never execute downloaded installers."""
import hashlib
from http.client import HTTPException
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
from urllib.request import urlopen
import webbrowser
from zipfile import ZipFile

from figure_environment import DATA, ENTRY, HF, MS, ROOT, SOURCES, WEIGHT, interpreter

WORK = ROOT / ".installer"
CACHE = WORK / "downloads"
VERSIONS = json.loads((ROOT / "scripts/versions.json").read_text(encoding="utf8"))


def matches(path, expected):
    if not path.is_file():
        return False
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest() == expected


def fetch(url, dest, expected):
    if matches(dest, expected):
        return dest
    dest.parent.mkdir(exist_ok=True, parents=True)
    for attempt in range(1, 6):
        print(f"下载 {dest.name} ({attempt}/5)")
        partial = None
        try:
            with tempfile.NamedTemporaryFile(dir=dest.parent, delete=False) as out:
                partial = Path(out.name)
                with urlopen(url, timeout=120) as response:
                    while block := response.read(1024 * 1024):
                        out.write(block)
                        if out.tell() % (100 * 1024 * 1024) == 0:
                            print(f"  {out.tell() // 1048576} MB")
            if not matches(partial, expected):
                raise ValueError(f"{dest.name} SHA-256 校验失败")
            partial.replace(dest)
            return dest
        except (HTTPException, OSError, ValueError) as exc:
            if attempt == 5:
                raise OSError(f"{dest.name} 下载失败，已尝试 5 次：{exc}") from exc
            print(exc)
            time.sleep(attempt * 2)
        finally:
            if partial is not None:
                partial.unlink(missing_ok=True)


def source(name):
    repo, commit, digest = VERSIONS[name]
    dest = SOURCES[name]
    marker = dest / ".studio-version"
    if (dest / ENTRY[name]).is_file():
        if marker.exists() and marker.read_text().strip() != commit:
            raise ValueError(f"{dest} 版本不匹配，请先备份旧源码再安装。")
        if not marker.exists():
            print(f"沿用已有源码 {dest}，不覆盖本地修改。")
        return
    archive = fetch(f"https://codeload.github.com/{repo}/zip/{commit}", CACHE / (name + ".zip"), digest)
    with tempfile.TemporaryDirectory(dir=WORK) as stage:
        with ZipFile(archive) as z:
            z.extractall(stage)
        package = Path(stage) / (repo.split('/')[1] + '-' + commit)
        if not (package / ENTRY[name]).is_file():
            raise ValueError(f"{name} 压缩包结构不符")
        # Restore missing files only, including when the user's venv already exists.
        for file in package.rglob('*'):
            target = dest / file.relative_to(package)
            if file.is_file() and not target.exists():
                target.parent.mkdir(parents=True, exist_ok=True)
                file.rename(target)
        marker.write_text(commit)


def data_valid(folder=DATA):
    for split, digest in VERSIONS["json"].items():
        path = folder / (split + ".json")
        if not matches(path, digest):
            return False
        for row in json.loads(path.read_text(encoding="utf8")):
            image = folder / row["path_to_gt_image"]
            if not image.is_file() or image.stat().st_size == 0:
                return False
    return True


def dataset(china):
    if data_valid():
        print("参考图库已校验")
        return
    host = "hf-mirror.com" if china else "huggingface.co"
    for split, digest in VERSIONS["parquet"].items():
        rel = f"diagram/{split}-00000-of-00001.parquet"
        url = f"https://{host}/datasets/dwzhu/PaperBananaBench/resolve/{VERSIONS['benchmark']}/data/{rel}"
        fetch(url, CACHE / rel, digest)
    with tempfile.TemporaryDirectory(dir=WORK) as tmp:
        subprocess.run([interpreter("paperbanana"), "-X", "utf8", SOURCES["paperbanana"] / "scripts/prepare_bench.py",
                        "--tasks", "diagram", "--data-dir", tmp, "--parquet-dir", CACHE], check=True)
        folder = Path(tmp) / "PaperBananaBench/diagram"
        if not data_valid(folder):
            raise ValueError("参考图库校验失败")
        for file in folder.rglob('*'):
            if file.is_file():
                target = DATA / file.relative_to(folder)
                target.parent.mkdir(parents=True, exist_ok=True)
                file.replace(target)


def import_weight(path, dest=WEIGHT):
    digest = VERSIONS["checkpoint"]
    if not matches(path, digest):
        raise ValueError("权重 SHA-256 不匹配。请选择原版 sam3.pt。")
    if dest.exists():
        if matches(dest, digest):
            return
        raise ValueError(f"请先备份并移走原文件 {dest}，再导入。")
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as stage:
        copy = Path(stage) / "sam3.pt"
        shutil.copyfile(path, copy)
        if not matches(copy, digest):
            raise ValueError("权重复制后校验失败")
        copy.rename(dest)


def weights(path=None):
    if path:
        import_weight(Path(path))
        return
    if matches(WEIGHT, VERSIONS["checkpoint"]):
        print("已有 SAM3 权重校验通过")
        return
    if WEIGHT.exists():
        raise ValueError(f"权重校验失败，请备份并移走 {WEIGHT} 后重试。")
    while True:
        print(f"\n请遵守平台访问条件和模型许可。\n魔搭社区 {MS}\nHugging Face {HF}")
        option = input("[1] 打开魔搭社区  [2] 打开 Hugging Face  [3] 导入已有文件  [4] 从魔搭下载约 3.45 GB  [回车] 暂时跳过：").strip()
        if option in ("1", "2"):
            webbrowser.open(MS if option == "1" else HF)
        elif option == "3":
            local = input("输入或拖入 sam3.pt 文件路径：").strip().strip('"')
            if local:
                import_weight(Path(local))
                return
        elif option == "4":
            if input("确认已阅读并符合魔搭页面的使用条件，开始下载？[y/N] ").lower() == "y":
                fetch(MS + "/resolve/master/sam3.pt", WEIGHT, VERSIONS["checkpoint"])
                return
        elif option in ("", "0"):
            print("已跳过权重，可稍后运行 install.bat 选 6。")
            return
