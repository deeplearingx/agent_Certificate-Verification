"""通过项目正式 MinerU 管线为指定 PDF 回填 ``local_md`` 缓存。

Windows 上 MinerU 会启动子进程，不能通过 ``python -`` 或 ``python -c`` 调用；
本脚本提供一个可复用的文件入口，保证参数核验开发时缺失的 PDF 能以与应用一致的
解析配置生成 Markdown。

示例：
    D:/conda_envs/langchain/python.exe scripts/backfill_pdf_md.py pdf/函数/xxx.pdf
"""

from __future__ import annotations

import argparse
import sys
import threading
from pathlib import Path


# 直接执行 ``python scripts/backfill_pdf_md.py`` 时，Python 只会把 scripts/
# 加入 sys.path；显式加入项目根目录，保持与应用启动入口一致。
REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))

from langchain_app.core import pdf_to_md_first_step
from langchain_app.utils import get_app_config


def main() -> int:
    parser = argparse.ArgumentParser(description="回填指定 PDF 的 local_md 缓存")
    parser.add_argument("pdf", nargs="+", type=Path, help="待解析 PDF 路径")
    args = parser.parse_args()

    config = get_app_config()
    failed: list[Path] = []
    for pdf_path in args.pdf:
        resolved = pdf_path.resolve()
        if not resolved.is_file():
            print(f"[ERROR] PDF 不存在: {pdf_path}")
            failed.append(pdf_path)
            continue

        result = pdf_to_md_first_step(
            resolved,
            config,
            None,
            threading.Event(),
            lang="ch",
        )
        if result is None or not result.is_file():
            print(f"[ERROR] 未生成 Markdown: {resolved}")
            failed.append(resolved)
            continue
        print(f"[OK] {resolved.name} -> {result}")

    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
