#!/usr/bin/env python3
"""Conservative pre-release scan for credentials and personal migration data."""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

SKIP_DIRS = {".git", ".venv", "venv", "__pycache__", "dist", ".pytest_cache"}
DENY_FILENAMES = {"cookie.txt", "wp_import_config.txt", ".env"}
DENY_SUFFIXES = {".html", ".sqlite", ".sqlite3", ".db", ".log"}
RULES = {
    "GitHub token": re.compile(
        r"\b(?:gh[opusr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})\b"
    ),
    "Cookie header/value": re.compile(
        r"(?i)\b(?:cookie|set-cookie)\s*[:=]\s*[A-Za-z0-9_%-]{1,64}=[^;\s]{3,}"
    ),
    "WordPress app password": re.compile(
        r"(?i)^\s*WP_APP_PASSWORD\s*=\s*(?!your_|xxxx|change_me|你的).{8,}\s*$"
    ),
    "private key": re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    "Windows user profile": re.compile(r"(?i)\b[A-Z]:\\Users\\[^\\\s]+\\"),
    "email address": re.compile(
        r"\b[A-Z0-9._%+-]+@(?!example\.com\b)[A-Z0-9.-]+\.[A-Z]{2,}\b", re.IGNORECASE
    ),
}


def iter_files(root: Path):
    for path in root.rglob("*"):
        if not path.is_file() or any(part in SKIP_DIRS for part in path.parts):
            continue
        yield path


def main() -> int:
    parser = argparse.ArgumentParser(
        description="扫描准备公开发布的目录是否含常见隐私数据"
    )
    parser.add_argument("path", nargs="?", default=".")
    args = parser.parse_args()
    root = Path(args.path).expanduser().resolve()
    findings: list[tuple[Path, int, str]] = []
    for path in iter_files(root):
        relative = path.relative_to(root)
        lower_name = path.name.lower()
        if lower_name in DENY_FILENAMES or path.suffix.lower() in DENY_SUFFIXES:
            findings.append((relative, 0, "禁止发布的文件类型或文件名"))
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for line_number, line in enumerate(text.splitlines(), 1):
            for rule, pattern in RULES.items():
                if pattern.search(line):
                    findings.append((relative, line_number, rule))
    if findings:
        print("[FAIL] 发现可能的隐私或凭据内容（不回显原文）：", file=sys.stderr)
        for path, line, rule in findings:
            where = f"{path}:{line}" if line else str(path)
            print(f"  {where} | {rule}", file=sys.stderr)
        return 1
    print(f"[OK] 未发现已知的凭据、个人路径、邮箱或迁移数据：{root}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
