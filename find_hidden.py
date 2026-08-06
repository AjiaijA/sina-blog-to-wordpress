#!/usr/bin/env python3
"""Compare public and owner indexes and optionally download owner-only articles."""

from __future__ import annotations

import argparse
import csv
import secrets
import sys
import time
from pathlib import Path

import requests

from sina2wp_common import (
    Sina2WpError,
    atomic_write_json,
    decode_html,
    load_cookie,
    load_index,
    looks_like_article,
    looks_like_login_page,
    normalized_index_item,
    parse_article_metadata,
    validate_sina_article_url,
)
from sina_crawler import build_session

RANDOM = secrets.SystemRandom()


def find_hidden(
    public_items: list[dict], owner_items: list[dict]
) -> list[dict[str, str]]:
    public_ids = {
        normalized_index_item(item)["id"]
        for item in public_items
        if normalized_index_item(item)["id"]
    }
    owner_map = {
        normalized_index_item(item)["id"]: normalized_index_item(item)
        for item in owner_items
        if normalized_index_item(item)["id"]
    }
    result = [
        item for article_id, item in owner_map.items() if article_id not in public_ids
    ]
    result.sort(key=lambda item: (item["date_guess"], item["title_guess"], item["id"]))
    return result


def write_csv(path: Path, rows: list[dict[str, str]]) -> None:
    fields = ["id", "url", "title_guess", "date_guess"]
    with path.open("w", newline="", encoding="utf-8-sig") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            writer.writerow({key: row.get(key, "") for key in fields})


def download_hidden(
    hidden: list[dict[str, str]],
    outdir: Path,
    cookies: dict[str, str] | None,
    timeout: float,
    delay: float,
    jitter: float,
    force: bool,
) -> list[dict[str, str]]:
    downloads = outdir / "downloads"
    downloads.mkdir(parents=True, exist_ok=True)
    session = build_session(cookies)
    downloaded: list[dict[str, str]] = []

    for item in hidden:
        article_id = item["id"]
        url = validate_sina_article_url(item["url"])
        target = downloads / f"{article_id}.html"
        if target.exists() and not force:
            downloaded.append({**item, "filename": target.name})
            print(f"  [SKIP] {target.name}")
            continue
        response = session.get(url, timeout=timeout, allow_redirects=True)
        response.raise_for_status()
        text, _ = decode_html(response.content, response.headers.get("Content-Type"))
        if looks_like_login_page(response.url, text) or not looks_like_article(text):
            hint = (
                "请提供有效的 --cookie-file 或 --cookie-env 后重试。"
                if not cookies
                else "Cookie 可能已失效，请重新获取后重试。"
            )
            raise Sina2WpError(
                f"{article_id} 未返回可识别的文章正文；{hint}已停止，避免把登录页当作文章保存。"
            )
        metadata = parse_article_metadata(
            response.content, response.headers.get("Content-Type")
        )
        target.write_bytes(response.content)
        record = {
            **item,
            "filename": target.name,
            "title_guess": metadata["title"] or item["title_guess"],
            "date_guess": metadata["date"] or item["date_guess"],
        }
        downloaded.append(record)
        print(f"  [SAVE] {target.name} | {record['title_guess'] or '(无标题)'}")
        time.sleep(max(0.0, delay + RANDOM.uniform(-jitter, jitter)))
    return downloaded


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="找出仅登录后可见的新浪博客文章")
    parser.add_argument("--public-index", required=True, help="公开视角 index.json")
    parser.add_argument("--owner-index", required=True, help="登录视角 index.json")
    parser.add_argument("--outdir", required=True, help="报告和下载输出目录")
    parser.add_argument(
        "--download", action="store_true", help="同时下载差集文章；默认只生成清单"
    )
    auth = parser.add_mutually_exclusive_group()
    auth.add_argument(
        "--cookie-file", help="仅在公开直链不可访问时使用的本地 Cookie 文件"
    )
    auth.add_argument(
        "--cookie-env", help="仅在公开直链不可访问时读取 Cookie 的环境变量名"
    )
    parser.add_argument("--delay", type=float, default=1.0)
    parser.add_argument("--jitter", type=float, default=0.3)
    parser.add_argument("--timeout", type=float, default=30.0)
    parser.add_argument("--force", action="store_true")
    return parser


def main() -> int:
    args = build_parser().parse_args()
    try:
        public = load_index(args.public_index)
        owner = load_index(args.owner_index)
        hidden = find_hidden(public, owner)
        outdir = Path(args.outdir).expanduser().resolve()
        outdir.mkdir(parents=True, exist_ok=True)
        atomic_write_json(outdir / "hidden_only.json", hidden)
        write_csv(outdir / "hidden_only.csv", hidden)
        print(f"[INFO] 差集共 {len(hidden)} 篇。")
        if args.download:
            cookies = load_cookie(args.cookie_file, args.cookie_env)
            downloaded = download_hidden(
                hidden,
                outdir,
                cookies,
                args.timeout,
                args.delay,
                args.jitter,
                args.force,
            )
            atomic_write_json(outdir / "hidden_index.json", downloaded)
            print(
                f"[DONE] 已验证并保存 {len(downloaded)} 篇：{outdir / 'hidden_index.json'}"
            )
        else:
            print("[DONE] 只生成清单；未读取 Cookie，也未下载文章。")
        return 0
    except (Sina2WpError, requests.RequestException, OSError) as exc:
        print(f"[FATAL] {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
