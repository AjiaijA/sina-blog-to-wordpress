#!/usr/bin/env python3
"""Download public or owner-visible Sina Blog articles to local HTML files."""

from __future__ import annotations

import argparse
import secrets
import sys
import time
from pathlib import Path
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from sina2wp_common import (
    ARTICLE_RE,
    Sina2WpError,
    article_id_from_url,
    atomic_write_json,
    decode_html,
    deduplicate,
    load_cookie,
    load_index,
    looks_like_login_page,
    parse_article_metadata,
    validate_uid,
)

LIST_URL = "https://blog.sina.com.cn/s/articlelist_{uid}_0_{page}.html"
RANDOM = secrets.SystemRandom()
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126 Safari/537.36",
    "Referer": "https://blog.sina.com.cn/",
}


def build_session(cookies: dict[str, str] | None = None) -> requests.Session:
    session = requests.Session()
    session.headers.update(HEADERS)
    if cookies:
        session.cookies.update(cookies)
    retry = Retry(
        total=3,
        connect=3,
        read=3,
        backoff_factor=0.8,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=frozenset({"GET"}),
    )
    session.mount("https://", HTTPAdapter(max_retries=retry))
    return session


def extract_article_links(html_text: str) -> list[str]:
    soup = BeautifulSoup(html_text, "lxml")
    links: dict[str, str] = {}
    for anchor in soup.find_all("a", href=True):
        href = str(anchor["href"])
        match = ARTICLE_RE.search(href)
        if match:
            url = (
                href
                if href.startswith(("http://", "https://"))
                else urljoin("https://blog.sina.com.cn", match.group(0))
            )
            links[article_id_from_url(url)] = url.replace("http://", "https://", 1)
    return [links[key] for key in sorted(links)]


def fetch_list(
    session: requests.Session, uid: str, page: int, timeout: float
) -> tuple[list[str], requests.Response, str]:
    url = LIST_URL.format(uid=uid, page=page)
    response = session.get(url, timeout=timeout, allow_redirects=True)
    response.raise_for_status()
    text, _ = decode_html(response.content, response.headers.get("Content-Type"))
    return extract_article_links(text), response, text


def crawl(args: argparse.Namespace) -> int:
    uid = validate_uid(args.uid)
    cookies = load_cookie(args.cookie_file, args.cookie_env)
    owner_mode = bool(cookies)
    session = build_session(cookies)
    public_session = build_session()
    outdir = Path(args.outdir).expanduser().resolve()
    outdir.mkdir(parents=True, exist_ok=True)
    index_path = outdir / "index.json"
    index = load_index(index_path) if index_path.exists() else []
    index_by_id = {str(item.get("id")): item for item in index if item.get("id")}
    empty_pages = 0
    page = args.start

    while True:
        if args.end is not None and page > args.end:
            break
        if args.max_pages and page >= args.start + args.max_pages:
            break
        list_url = LIST_URL.format(uid=uid, page=page)
        print(f"[LIST] 第 {page} 页：{list_url}")
        links, response, text = fetch_list(session, uid, page, args.timeout)
        if owner_mode and looks_like_login_page(response.url, text):
            raise Sina2WpError("新浪将请求重定向到登录页；Cookie 已失效或不完整。")
        if owner_mode and page == args.start and not links:
            public_links, _, _ = fetch_list(public_session, uid, page, args.timeout)
            if public_links:
                raise Sina2WpError(
                    "携带 Cookie 时列表页跳转或返回空响应，但公开访问正常。Cookie 可能失效，"
                    "也可能是新浪已限制登录态旧列表接口；请重新获取 Cookie 后复测。"
                )
        if not links:
            empty_pages += 1
            print("[LIST] 本页没有识别到文章。")
            if args.stop_on_empty or empty_pages >= 2:
                break
            page += 1
            time.sleep(args.delay)
            continue
        empty_pages = 0
        print(f"[LIST] 识别到 {len(links)} 篇。")

        for url in links:
            article_id = article_id_from_url(url)
            target = outdir / f"{article_id}.html"
            if target.exists() and not args.force:
                if article_id not in index_by_id:
                    existing = target.read_bytes()
                    metadata = parse_article_metadata(existing)
                    index_by_id[article_id] = {
                        "id": article_id,
                        "url": url,
                        "filename": target.name,
                        "encoding_detected": metadata["encoding"],
                        "title_guess": metadata["title"],
                        "date_guess": metadata["date"],
                    }
                    atomic_write_json(
                        index_path, deduplicate(list(index_by_id.values()))
                    )
                print(f"  [SKIP] {target.name}")
                continue
            try:
                article = session.get(url, timeout=args.timeout, allow_redirects=True)
                article.raise_for_status()
                article_text, _ = decode_html(
                    article.content, article.headers.get("Content-Type")
                )
                if owner_mode and looks_like_login_page(article.url, article_text):
                    raise Sina2WpError("文章请求进入登录页，Cookie 已失效。")
                metadata = parse_article_metadata(
                    article.content, article.headers.get("Content-Type")
                )
                target.write_bytes(article.content)
                if args.write_utf8_view:
                    (outdir / f"{article_id}.utf8.html").write_text(
                        article_text, encoding="utf-8"
                    )
                record = {
                    "id": article_id,
                    "url": url,
                    "filename": target.name,
                    "encoding_detected": metadata["encoding"],
                    "title_guess": metadata["title"],
                    "date_guess": metadata["date"],
                }
                index_by_id[article_id] = record
                atomic_write_json(index_path, deduplicate(list(index_by_id.values())))
                print(f"  [SAVE] {target.name} | {metadata['title'] or '(无标题)'}")
            except (requests.RequestException, Sina2WpError) as exc:
                print(f"  [WARN] {article_id}：{exc}", file=sys.stderr)
            time.sleep(max(0.0, args.delay + RANDOM.uniform(-args.jitter, args.jitter)))

        atomic_write_json(index_path, deduplicate(list(index_by_id.values())))
        page += 1
        time.sleep(max(0.0, args.delay + RANDOM.uniform(-args.jitter, args.jitter)))

    atomic_write_json(index_path, deduplicate(list(index_by_id.values())))
    print(f"[DONE] 索引共 {len(index_by_id)} 篇：{index_path}")
    print(f"[MODE] {'登录视角（Cookie 内容未写入输出）' if owner_mode else '公开视角'}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="保存新浪博客文章 HTML，并生成 index.json"
    )
    parser.add_argument("--uid", required=True, help="新浪博客 UID（数字）")
    parser.add_argument("--outdir", required=True, help="输出目录")
    parser.add_argument("--start", type=int, default=1, help="起始页，默认 1")
    parser.add_argument(
        "--end", type=int, help="结束页（含）；不填则遇到连续空页后停止"
    )
    parser.add_argument(
        "--max-pages", type=int, default=0, help="最多处理页数；0 表示不限制"
    )
    parser.add_argument("--delay", type=float, default=1.0, help="请求间隔秒数")
    parser.add_argument("--jitter", type=float, default=0.2, help="随机抖动秒数")
    parser.add_argument("--timeout", type=float, default=30.0, help="单次请求超时秒数")
    parser.add_argument("--force", action="store_true", help="覆盖已存在的 HTML")
    parser.add_argument(
        "--write-utf8-view", action="store_true", help="额外生成 UTF-8 预览文件"
    )
    parser.add_argument(
        "--stop-on-empty", action="store_true", help="遇到首个空页即停止"
    )
    auth = parser.add_mutually_exclusive_group()
    auth.add_argument("--cookie-file", help="本地 Cookie 文件；禁止提交到 Git")
    auth.add_argument(
        "--cookie-env", default=None, help="读取 Cookie 的环境变量名，例如 SINA_COOKIE"
    )
    return parser


def main() -> int:
    try:
        return crawl(build_parser().parse_args())
    except (Sina2WpError, requests.RequestException) as exc:
        print(f"[FATAL] {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
