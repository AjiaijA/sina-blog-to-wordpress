#!/usr/bin/env python3
"""Deduplicate a Sina crawler index without modifying the source file."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from sina2wp_common import Sina2WpError, atomic_write_json, deduplicate, load_index


def main() -> int:
    parser = argparse.ArgumentParser(description="按字段去重新浪博客 index.json")
    parser.add_argument("--input", required=True, help="输入 index.json")
    parser.add_argument(
        "--output", help="输出路径；默认在原文件旁生成 index_clean.json"
    )
    parser.add_argument("--key", default="id", help="去重字段，默认 id")
    args = parser.parse_args()
    source = Path(args.input).expanduser().resolve()
    target = (
        Path(args.output).expanduser().resolve()
        if args.output
        else source.with_name("index_clean.json")
    )
    try:
        items = load_index(source)
        clean = deduplicate(items, args.key)
        atomic_write_json(target, clean)
    except Sina2WpError as exc:
        print(f"[FATAL] {exc}", file=sys.stderr)
        return 2
    print(f"[DONE] 原始 {len(items)} 条，去重后 {len(clean)} 条：{target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
