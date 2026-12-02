"""让整个项目文件夹可以整体搬走：自动修复 venv 里写死的底座路径。

Windows 上创建 venv 时，base Python 的绝对路径会写进 `pyvenv.cfg` 的
home / executable / command 三个字段。之后把项目目录改名、换盘、拷到另一台
机器，这三个字段还是老路径，venv 里的 python.exe 就找不到标准库，整个环境
失效（报 "No Python at ..." 或者静默退出）。

本模块只做一件事：把这几个字段改写成**项目内** `.python311` 的真实位置，
其他内容一个字不动；路径本来就对就不写盘。

用法（换路径后跑一次，或者由 识别.cmd / 跑.cmd 自动调用）：

    .python311\\python.exe src\\portable.py

只用标准库，任何 3.8+ 的 Python 都能跑。omr.py 启动时也会调用本模块，
所以 .venv-omr 会被自动修；`.venv` 自己的修复必须靠上面这条命令，
因为 .venv 已经坏掉的时候，它里面的 python 根本跑不起来。
"""

from __future__ import annotations

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

BASE_NAME = ".python311"
VENV_NAMES = (".venv", ".venv-omr")

# 这三个字段都指向 base Python，搬目录后全部失效
PATH_KEYS = ("home", "executable", "command")


def base_python(root: str = ROOT) -> str:
    return os.path.join(root, BASE_NAME, "python.exe")


def _read_cfg(path: str) -> tuple[list[tuple[str, str]], list[str]]:
    """返回 (键值对按原顺序, 无法解析的原始行)。"""
    pairs: list[tuple[str, str]] = []
    others: list[str] = []
    with open(path, encoding="utf-8", errors="replace") as f:
        for raw in f:
            line = raw.rstrip("\r\n")
            if not line.strip() or line.lstrip().startswith("#"):
                others.append(line)
                continue
            if "=" in line:
                k, v = line.split("=", 1)
                pairs.append((k.strip(), v.strip()))
            else:
                others.append(line)
    return pairs, others


def fix_venv(root: str, venv_name: str, verbose: bool = True) -> bool:
    """把某个 venv 的 pyvenv.cfg 指向项目内的 .python311。返回是否改动了。"""
    cfg = os.path.join(root, venv_name, "pyvenv.cfg")
    venv_dir = os.path.join(root, venv_name)
    if not os.path.isdir(venv_dir):
        return False
    if not os.path.exists(cfg):
        if verbose:
            print(f"  [跳过] {venv_name}：没有 pyvenv.cfg（不是 venv 目录？）")
        return False

    base = os.path.join(root, BASE_NAME)
    base_exe = os.path.join(base, "python.exe")
    if not os.path.exists(base_exe):
        raise SystemExit(f"找不到项目内的 Python：{base_exe}\n"
                         f"{BASE_NAME} 目录缺失，环境不完整。")

    want = {
        "home": base,
        "executable": base_exe,
        "command": f"{base_exe} -m venv {venv_dir}",
    }

    pairs, others = _read_cfg(cfg)
    have = dict(pairs)
    changed = False
    new_pairs: list[tuple[str, str]] = []
    seen = set()
    for k, v in pairs:
        seen.add(k)
        if k in want and v != want[k]:
            new_pairs.append((k, want[k]))
            changed = True
        else:
            new_pairs.append((k, v))
    for k in PATH_KEYS:
        if k not in seen:
            new_pairs.append((k, want[k]))
            changed = True

    if not changed:
        if verbose:
            print(f"  [正常] {venv_name}：路径已经指向 {base}")
        return False

    old_home = have.get("home", "?")
    with open(cfg, "w", encoding="utf-8", newline="\n") as f:
        for k, v in new_pairs:
            f.write(f"{k} = {v}\n")
        for line in others:
            f.write(line + "\n")
    if verbose:
        print(f"  [修复] {venv_name}")
        print(f"         {old_home}  →  {base}")
    return True


def ensure(verbose: bool = True) -> int:
    """修所有 venv，返回修好的个数。"""
    n = 0
    for name in VENV_NAMES:
        if fix_venv(ROOT, name, verbose=verbose):
            n += 1
    return n


def check(verbose: bool = True) -> bool:
    """只检查不修改，返回是否全部正常。"""
    ok = True
    base = os.path.join(ROOT, BASE_NAME)
    for name in VENV_NAMES:
        cfg = os.path.join(ROOT, name, "pyvenv.cfg")
        if not os.path.exists(cfg):
            continue
        pairs, _ = _read_cfg(cfg)
        home = dict(pairs).get("home", "")
        good = os.path.normcase(os.path.normpath(home)) == os.path.normcase(os.path.normpath(base))
        if verbose:
            print(f"  {'OK  ' if good else 'BAD '} {name}: home = {home}")
        ok = ok and good
    return ok


def main() -> int:
    if not os.path.exists(base_python()):
        print(f"错误：{base_python()} 不存在，{BASE_NAME} 目录不完整。")
        return 1
    print(f"项目位置：{ROOT}")
    print(f"底座 Python：{base_python()}")
    n = ensure(verbose=True)
    if n == 0:
        print("环境正常，无需修复。")
    else:
        print(f"已修复 {n} 个环境。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
