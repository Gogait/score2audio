"""成品库

约定：`out/` 里每首成品是 **一对** 文件——
    xxx.mp3           音频
    xxx.json          元数据（来源、时长、速度、识别到的力度……）

界面完全靠扫这个目录来生成历史列表，不另建数据库。好处是不会出现
"记录里说有、磁盘上没有"的对不上；用户在资源管理器里删了 mp3，界面下次
刷新就自然少一条。
"""

from __future__ import annotations

import json
import os
import shutil
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUT = ROOT / "out"
CACHE_DIR = ROOT / "cache"
CONFIG_PATH = ROOT / "gui_config.json"

META_VERSION = 1


# --------------------------------------------------------------------------- #
# 配置
# --------------------------------------------------------------------------- #

DEFAULT_CONFIG = {
    # 存相对项目根的路径：整个文件夹搬走以后成品库还指得对
    "out_dir": "out",
    "tempo_mode": "auto",     # auto | manual
    "tempo_value": 90,
    "read_marks": True,       # 识别力度/速度标记
    "keep_wav": False,        # 保留中间 wav
    "xml_only": False,        # 仅生成过渡 MusicXML，不生成音频
    "pdf_pages": "all",
}


def resolve_path(value: str) -> Path:
    """配置里的相对路径一律按项目根解析，绝对路径原样用。"""
    p = Path(value)
    return p if p.is_absolute() else (ROOT / p)


def load_config() -> dict:
    cfg = dict(DEFAULT_CONFIG)
    try:
        with open(CONFIG_PATH, encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            cfg.update({k: v for k, v in data.items() if k in cfg})
    except (OSError, ValueError):
        pass

    out = resolve_path(str(cfg["out_dir"]))
    # 配置可能是从别的机器带过来的，盘符都不在了就回落到项目内的 out/
    try:
        out.mkdir(parents=True, exist_ok=True)
    except OSError:
        out = DEFAULT_OUT
        out.mkdir(parents=True, exist_ok=True)
    cfg["out_dir"] = str(out)
    return cfg


def save_config(cfg: dict) -> None:
    data = dict(cfg)
    try:
        data["out_dir"] = str(Path(data["out_dir"]).relative_to(ROOT))
    except ValueError:
        pass                                    # 用户在项目外另选的目录，按绝对路径存
    try:
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except OSError:
        pass


# --------------------------------------------------------------------------- #
# 条目
# --------------------------------------------------------------------------- #

@dataclass
class Item:
    mp3: Path
    meta: dict
    orphan: bool = False          # True = 只有元数据，mp3 已经不在

    # -- 展示字段 ------------------------------------------------------- #
    @property
    def title(self) -> str:
        return str(self.meta.get("title") or self.mp3.stem)

    @property
    def source_name(self) -> str:
        return str(self.meta.get("source_name") or "—")

    @property
    def kind(self) -> str:
        return str(self.meta.get("kind") or "")

    @property
    def created_time(self) -> str:
        raw = self.meta.get("created")
        if raw:
            try:
                return datetime.fromisoformat(str(raw)).strftime("%m-%d %H:%M")
            except ValueError:
                pass
        try:
            return datetime.fromtimestamp(self.mp3.stat().st_mtime).strftime("%m-%d %H:%M")
        except OSError:
            return "—"

    @property
    def duration_text(self) -> str:
        d = self.meta.get("duration")
        try:
            d = float(d)
        except (TypeError, ValueError):
            return "—"
        if d <= 0:
            return "—"
        m, s = divmod(int(round(d)), 60)
        return f"{m}:{s:02d}"

    @property
    def size_text(self) -> str:
        try:
            n = self.mp3.stat().st_size
        except OSError:
            return "—"
        if n >= 1024 * 1024:
            return f"{n / 1024 / 1024:.1f} MB"
        return f"{n / 1024:.0f} KB"

    @property
    def tempo_text(self) -> str:
        t = self.meta.get("tempo")
        if not t:
            return "—"
        return f"{int(t)}"

    @property
    def pages_text(self) -> str:
        p = self.meta.get("pages") or 1
        try:
            p = int(p)
        except (TypeError, ValueError):
            return "—"
        return f"{p} 页" if p > 1 else "1 页"

    @property
    def detail(self) -> str:
        """给状态栏用的一行摘要。"""
        bits = []
        if self.meta.get("dynamics"):
            names = " ".join(self.meta.get("dynamics_names") or [])
            bits.append(f"力度 {self.meta['dynamics']} 处" + (f"（{names}）" if names else ""))
        if self.meta.get("tempo_source"):
            bits.append(f"速度来源 {self.meta['tempo_source']}")
        if self.meta.get("engine"):
            bits.append(str(self.meta["engine"]))
        return " · ".join(bits)

    @property
    def warnings(self) -> list[str]:
        w = self.meta.get("warnings")
        return [str(x) for x in w] if isinstance(w, list) else []


def _read_meta(path: Path) -> dict | None:
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def load_items(out_dir: Path | str) -> list[Item]:
    """扫 out 目录。mp3 与 json 各自独立扫描，缺一半也能列出来。"""
    d = Path(out_dir)
    items: list[Item] = []
    if not d.exists():
        return items

    seen: set[str] = set()
    for js in sorted(d.glob("*.json")):
        meta = _read_meta(js)
        if meta is None or meta.get("version") != META_VERSION:
            continue
        mp3 = js.with_suffix(".mp3")
        items.append(Item(mp3=mp3, meta=meta, orphan=not mp3.exists()))
        seen.add(js.stem.lower())

    # 没有元数据的 mp3（以前版本生成的）也列出来，只是信息少
    for mp3 in d.glob("*.mp3"):
        if mp3.stem.lower() in seen:
            continue
        try:
            st = mp3.stat()
        except OSError:
            continue
        items.append(Item(mp3=mp3, meta={
            "version": META_VERSION,
            "title": mp3.stem,
            "source_name": "（旧文件）",
            "created": datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds"),
        }))

    items.sort(key=lambda it: str(it.meta.get("created") or ""), reverse=True)
    return items


def unique_stem(out_dir: Path | str, title: str, when: datetime | None = None) -> str:
    """生成不重名的文件名主干：标题_20261106-1040"""
    d = Path(out_dir)
    when = when or datetime.now()
    base = _safe_name(title) or "未命名"
    stem = f"{base}_{when.strftime('%Y%m%d-%H%M%S')}"
    n = 2
    while ((d / f"{stem}.mp3").exists()
           or (d / f"{stem}.json").exists()
           or (d / f"{stem}.musicxml").exists()):
        stem = f"{base}_{when.strftime('%Y%m%d-%H%M%S')}_{n}"
        n += 1
    return stem


_INVALID = '<>:"/\\|?*'


def _safe_name(name: str) -> str:
    name = "".join(("_" if ch in _INVALID else ch) for ch in str(name))
    name = " ".join(name.split()).strip(" .")
    return name[:80]


def write_meta(out_dir: Path | str, stem: str, meta: dict) -> Path:
    d = Path(out_dir)
    d.mkdir(parents=True, exist_ok=True)
    meta = dict(meta)
    meta["version"] = META_VERSION
    path = d / f"{stem}.json"
    with open(path, "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)
    return path


def delete_item(item: Item) -> list[str]:
    """删掉一条：mp3 + json（+ 可能残留的同名 wav/mid）。返回出错信息。"""
    errors: list[str] = []
    targets = [item.mp3.with_suffix(".mp3"), item.mp3.with_suffix(".json")]
    for t in targets:
        try:
            if t.exists():
                t.unlink()
        except OSError as exc:
            errors.append(f"{t.name}：{exc}")
    return errors


def clear_dir(out_dir: Path | str) -> list[str]:
    """清空成品库里的音频与元数据（保留其它文件）。"""
    d = Path(out_dir)
    errors: list[str] = []
    if not d.exists():
        return errors
    for it in load_items(d):
        errors += delete_item(it)
    # 兜底：扫一遍所有 mp3/json，包括没能解析出条目的
    for p in list(d.glob("*.mp3")) + list(d.glob("*.json")):
        try:
            if p.exists():
                p.unlink()
        except OSError as exc:
            errors.append(f"{p.name}：{exc}")
    return errors


def clear_cache(cache_dir: Path | str = CACHE_DIR) -> list[str]:
    """清中间产物。删不掉就跳过（可能正被占用）。"""
    d = Path(cache_dir)
    errors: list[str] = []
    if not d.exists():
        return errors
    for child in d.iterdir():
        try:
            if child.is_dir():
                shutil.rmtree(child, ignore_errors=True)
            else:
                child.unlink()
        except OSError as exc:
            errors.append(f"{child.name}：{exc}")
    return errors


def cache_size(cache_dir: Path | str = CACHE_DIR) -> int:
    d = Path(cache_dir)
    total = 0
    if not d.exists():
        return 0
    for root, _dirs, files in os.walk(d):
        for fn in files:
            try:
                total += os.path.getsize(os.path.join(root, fn))
            except OSError:
                pass
    return total


def find_musicxml(item, cache_dir: Path | str = CACHE_DIR) -> Path | None:
    """找到这首成品对应的 MusicXML（识谱结果）。

    优先看记录里存的 job_cache；老记录没有这段就按来源文件名去 cache/ 里找。
    """
    direct = str(item.meta.get("musicxml") or "")
    if direct and Path(direct).exists():
        return Path(direct)

    name = getattr(item, "source_name", "") or ""
    stem = Path(name).stem if name else ""
    # 进 homr 之前文件名会被改成纯 ASCII，这里按同样的规则还原
    safe = "".join(c for c in stem if c.isascii() and (c.isalnum() or c in "-_"))

    job_cache = str(item.meta.get("job_cache") or "")
    if job_cache:
        d = Path(job_cache)
        if d.is_dir():
            exact = d / f"{stem}.musicxml"
            if stem and exact.exists():
                return exact
            found = sorted(d.glob("*.musicxml"))
            if found:
                return found[0]

    root = Path(cache_dir)
    if not root.is_dir():
        return None
    for sub in sorted(root.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
        if not sub.is_dir():
            continue
        if stem:
            hit = sub / f"{stem}.musicxml"
            if hit.exists():
                return hit
    for key in (stem, safe):
        if not key:
            continue
        hits = list(root.glob(f"*/{key}.musicxml")) + list(root.glob(f"*/{key}*.musicxml"))
        if hits:
            return hits[0]
    return None
