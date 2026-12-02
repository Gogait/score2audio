"""PDF → 逐页 PNG（给识谱用）

跑在 .venv-omr 里（那里装了 PyMuPDF），由 omr.py 子进程调用。

用法：
  python pdf_pages.py 谱子.pdf --count                  → 只打印页数
  python pdf_pages.py 谱子.pdf --outdir D --pages 1-3   → 渲染指定页，每行一个 PNG 路径

为什么 300 DPI：A4 谱面在 300 DPI 下约 2480×3508，和 homr 训练用的
输入尺寸同一量级（项目里的示例谱是 2470×3100）。再高只增加耗时，识别率
不会更好；低于 200 DPI 小节线会糊，barline 检测开始出错。
"""

from __future__ import annotations

import argparse
import os
import sys

DPI = 300
# 超大页面（比如 A3 扫描件）限制长边，避免耗时爆炸
MAX_SIDE = 4200


def parse_pages(spec: str, total: int) -> list[int]:
    """'all' / '1' / '1-3' / '1,3,5' → 0-based 页索引列表。"""
    spec = (spec or "all").strip().lower()
    if spec in ("", "all", "*", "全部"):
        return list(range(total))
    out: list[int] = []
    for chunk in spec.replace("，", ",").split(","):
        chunk = chunk.strip()
        if not chunk:
            continue
        if "-" in chunk:
            a, _, b = chunk.partition("-")
            try:
                lo = int(a) if a.strip() else 1
                hi = int(b) if b.strip() else total
            except ValueError:
                continue
            for n in range(lo, hi + 1):
                if 1 <= n <= total and (n - 1) not in out:
                    out.append(n - 1)
        else:
            try:
                n = int(chunk)
            except ValueError:
                continue
            if 1 <= n <= total and (n - 1) not in out:
                out.append(n - 1)
    return sorted(out) or list(range(total))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("pdf")
    ap.add_argument("--count", action="store_true", help="只输出页数")
    ap.add_argument("--outdir", default="")
    ap.add_argument("--pages", default="all")
    ap.add_argument("--dpi", type=int, default=DPI)
    ap.add_argument("--prefix", default="", help="输出文件名前缀，默认用 PDF 名")
    args = ap.parse_args()

    try:
        import fitz  # PyMuPDF
    except ImportError:
        print("没装 PyMuPDF：请用 .venv-omr 里的 python 运行本脚本", file=sys.stderr)
        return 3

    doc = fitz.open(args.pdf)
    total = doc.page_count
    if args.count:
        print(total)
        return 0
    if total == 0:
        print("PDF 里没有页面", file=sys.stderr)
        return 2

    os.makedirs(args.outdir or ".", exist_ok=True)
    prefix = args.prefix or os.path.splitext(os.path.basename(args.pdf))[0]
    zoom = args.dpi / 72.0

    for i in parse_pages(args.pages, total):
        page = doc[i]
        rect = page.rect
        # 长边封顶
        z = zoom
        if max(rect.width, rect.height) * z > MAX_SIDE:
            z = MAX_SIDE / max(rect.width, rect.height)
        pix = page.get_pixmap(matrix=fitz.Matrix(z, z), alpha=False)
        name = f"{prefix}_p{i + 1:02d}.png"
        path = os.path.join(args.outdir, name)
        pix.save(path)
        print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
