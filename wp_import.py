#!/usr/bin/env python3
"""Safely preview or import local Sina HTML files into WordPress."""

from __future__ import annotations

import argparse
import base64
import hashlib
import ipaddress
import json
import mimetypes
import os
import re
import socket
import sys
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from urllib.parse import quote, urlparse
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup, Tag
from dateutil import parser as date_parser
from slugify import slugify

from sina2wp_common import CONTENT_SELECTORS, DATE_RE, Sina2WpError, decode_html

WP_KEYS = (
    "WP_BASE",
    "WP_USER",
    "WP_APP_PASSWORD",
    "DEFAULT_CATEGORY_SLUG",
    "DEFAULT_CATEGORY_NAME",
)
TITLE_SELECTORS = (
    "#blogh2Title",
    ".titName",
    "h2.titName",
    "h1#artibodyTitle",
    "h1",
    "title",
)
IMAGE_SOURCE_ATTRS = ("real_src", "data-original", "data-src", "src")
SHANGHAI = ZoneInfo("Asia/Shanghai")


def read_key_value_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def load_wp_config(config_path: str | None) -> dict[str, str]:
    values = dict.fromkeys(("WP_BASE", "WP_USER", "WP_APP_PASSWORD"), "")
    values.update(
        {"DEFAULT_CATEGORY_SLUG": "timemachine", "DEFAULT_CATEGORY_NAME": "时光机"}
    )
    for key in WP_KEYS:
        if os.getenv(key):
            values[key] = os.environ[key]
    if config_path:
        path = Path(config_path).expanduser().resolve()
        if not path.is_file():
            raise Sina2WpError(f"WordPress 配置文件不存在：{path}")
        values.update(read_key_value_file(path))
    missing = [
        key for key in ("WP_BASE", "WP_USER", "WP_APP_PASSWORD") if not values.get(key)
    ]
    if missing:
        raise Sina2WpError("缺少 WordPress 配置：" + ", ".join(missing))
    values["WP_BASE"] = values["WP_BASE"].rstrip("/")
    parsed = urlparse(values["WP_BASE"])
    if parsed.scheme != "https" and parsed.hostname not in {
        "localhost",
        "127.0.0.1",
        "::1",
    }:
        raise Sina2WpError("WP_BASE 必须使用 HTTPS（本机 localhost 测试除外）。")
    return values


def normalize_spaces(value: str) -> str:
    return re.sub(r"[\s\u00a0\u2009\u202f]+", " ", value or "").strip()


def title_slug(title: str, published: datetime) -> str:
    try:
        from pypinyin import Style, pinyin

        cjk = "".join(ch for ch in title if "\u4e00" <= ch <= "\u9fff")[:3]
        prefix = (
            "_".join(part[0] for part in pinyin(cjk, style=Style.NORMAL, strict=False))
            if cjk
            else ""
        )
    except ImportError:
        prefix = ""
    if not prefix:
        prefix = slugify(title, separator="_", lowercase=True)[:48].strip("_")
    digest = hashlib.sha256(normalize_spaces(title).encode("utf-8")).hexdigest()[:8]
    value = (
        f"{prefix}_{published:%Y%m%d}_{digest}"
        if prefix
        else f"post_{published:%Y%m%d}_{digest}"
    )
    return re.sub(r"_+", "_", re.sub(r"[^a-z0-9_]+", "_", value.lower())).strip("_")


def parse_datetime_candidate(value: str) -> datetime | None:
    value = normalize_spaces(value)
    if not value:
        return None
    match = DATE_RE.search(value)
    candidate = match.group(1) if match else value
    try:
        parsed = date_parser.parse(candidate, fuzzy=False)
    except (ValueError, OverflowError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=SHANGHAI)
    return parsed.astimezone(SHANGHAI)


def extract_tags(soup: BeautifulSoup) -> list[str]:
    tags: list[str] = []
    for selector in (".articalTag a", ".blog_tag a", "a[rel='tag']"):
        for node in soup.select(selector):
            value = normalize_spaces(node.get_text(" ", strip=True))
            if value:
                tags.append(value)
    meta = soup.select_one("meta[name='keywords']")
    if meta and meta.get("content"):
        tags.extend(re.split(r"[,，;；]", str(meta["content"])))
    unique: list[str] = []
    seen: set[str] = set()
    for tag in tags:
        tag = normalize_spaces(tag).lstrip("#")
        if tag and tag not in seen:
            seen.add(tag)
            unique.append(tag)
    return unique[:50]


@dataclass
class ParsedArticle:
    path: Path
    title: str
    content_html: str
    published: datetime | None
    tags: list[str]


def parse_article(path: Path, fallback: datetime | None = None) -> ParsedArticle:
    data = path.read_bytes()
    text, _ = decode_html(data)
    soup = BeautifulSoup(text, "lxml")
    title = ""
    for selector in TITLE_SELECTORS:
        node = soup.select_one(selector)
        if node and node.get_text(" ", strip=True):
            title = normalize_spaces(node.get_text(" ", strip=True))
            break
    if not title:
        raise Sina2WpError(f"无法识别标题：{path.name}")
    content: Tag | None = None
    for selector in CONTENT_SELECTORS:
        content = soup.select_one(selector)
        if content:
            break
    if content is None:
        content = soup.body
    if content is None:
        raise Sina2WpError(f"无法识别正文：{path.name}")
    for node in content.find_all(
        ["script", "style", "form", "iframe", "object", "embed"]
    ):
        node.decompose()
    date_candidates: list[str] = []
    for selector in (
        ".time",
        ".articalTitle .time",
        "time",
        "meta[property='article:published_time']",
    ):
        node = soup.select_one(selector)
        if not node:
            continue
        date_candidates.append(
            str(
                node.get("datetime")
                or node.get("content")
                or node.get_text(" ", strip=True)
            )
        )
    date_candidates.append(soup.get_text(" ", strip=True))
    published = next(
        (
            value
            for candidate in date_candidates
            if (value := parse_datetime_candidate(candidate))
        ),
        fallback,
    )
    return ParsedArticle(
        path=path,
        title=title,
        content_html=str(content),
        published=published,
        tags=extract_tags(soup),
    )


def is_safe_remote_url(url: str) -> bool:
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return False
    try:
        addresses = {
            item[4][0]
            for item in socket.getaddrinfo(
                parsed.hostname,
                parsed.port or (443 if parsed.scheme == "https" else 80),
            )
        }
    except socket.gaierror:
        return False
    for address in addresses:
        ip = ipaddress.ip_address(address)
        if (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_reserved
            or ip.is_multicast
            or ip.is_unspecified
        ):
            return False
    return True


class WordPressClient:
    def __init__(self, config: dict[str, str], timeout: float):
        self.base = config["WP_BASE"]
        self.timeout = timeout
        self.session = requests.Session()
        self.session.auth = (config["WP_USER"], config["WP_APP_PASSWORD"])
        self.session.headers.update({"User-Agent": "sina-blog-to-wordpress/1.0"})

    def get_json(self, path: str):
        response = self.session.get(self.base + path, timeout=self.timeout)
        response.raise_for_status()
        return response.json()

    def post_json(self, path: str, payload: dict):
        response = self.session.post(
            self.base + path, json=payload, timeout=max(self.timeout, 180)
        )
        if not response.ok:
            raise Sina2WpError(f"WordPress 写入失败：HTTP {response.status_code}")
        return response.json()

    def verify(self) -> None:
        self.get_json("/wp-json/wp/v2/users/me?context=edit")

    def ensure_category(self, slug: str, name: str) -> int:
        existing = self.get_json(f"/wp-json/wp/v2/categories?slug={quote(slug)}")
        if existing:
            return int(existing[0]["id"])
        return int(
            self.post_json("/wp-json/wp/v2/categories", {"slug": slug, "name": name})[
                "id"
            ]
        )

    def ensure_tag(self, name: str) -> int:
        slug = slugify(name, allow_unicode=True)
        existing = self.get_json(f"/wp-json/wp/v2/tags?slug={quote(slug)}")
        if existing:
            return int(existing[0]["id"])
        return int(
            self.post_json("/wp-json/wp/v2/tags", {"slug": slug, "name": name})["id"]
        )

    def post_exists(self, slug: str) -> bool:
        posts = self.get_json(
            f"/wp-json/wp/v2/posts?slug={quote(slug)}&context=edit&per_page=1"
        )
        return bool(posts)

    def upload_media(self, data: bytes, filename: str, content_type: str) -> dict:
        headers = {
            "Content-Disposition": f'attachment; filename="{filename.encode("ascii", "ignore").decode() or "image"}"',
            "Content-Type": content_type or "application/octet-stream",
        }
        response = self.session.post(
            self.base + "/wp-json/wp/v2/media",
            data=data,
            headers=headers,
            timeout=max(self.timeout, 180),
        )
        if not response.ok:
            raise Sina2WpError(f"图片上传失败：HTTP {response.status_code}")
        return response.json()


def image_bytes(
    source: str,
    article_path: Path,
    input_root: Path,
    timeout: float,
    max_bytes: int,
) -> tuple[bytes, str, str] | None:
    if source.startswith("data:"):
        match = re.fullmatch(
            r"data:([\w.+/-]+);base64,(.+)", source, re.IGNORECASE | re.DOTALL
        )
        if not match:
            return None
        data = base64.b64decode(match.group(2), validate=True)
        mime = match.group(1)
        filename = (
            "embedded_"
            + hashlib.sha256(data).hexdigest()[:12]
            + (mimetypes.guess_extension(mime) or ".bin")
        )
    elif source.startswith(("http://", "https://", "//")):
        url = "https:" + source if source.startswith("//") else source
        if not is_safe_remote_url(url):
            raise Sina2WpError(f"拒绝访问不安全的图片地址：{url}")
        response = requests.get(
            url,
            timeout=timeout,
            allow_redirects=True,
            headers={
                "User-Agent": "Mozilla/5.0",
                "Referer": "https://blog.sina.com.cn/",
            },
        )
        response.raise_for_status()
        if not is_safe_remote_url(response.url):
            raise Sina2WpError("图片重定向到私有或本机地址，已拒绝。")
        data = response.content
        mime = response.headers.get("Content-Type", "application/octet-stream").split(
            ";", 1
        )[0]
        filename = Path(urlparse(response.url).path).name or "image"
    else:
        local = (article_path.parent / source.split("?", 1)[0]).resolve()
        try:
            local.relative_to(input_root)
        except ValueError as exc:
            raise Sina2WpError(f"图片路径越出输入目录：{source}") from exc
        if not local.is_file():
            return None
        data = local.read_bytes()
        mime = mimetypes.guess_type(local.name)[0] or "application/octet-stream"
        filename = local.name
    if len(data) > max_bytes:
        raise Sina2WpError(
            f"图片超过大小上限：{filename}（{len(data) / 1024 / 1024:.1f} MiB）"
        )
    return data, filename, mime


def upload_and_rewrite_images(
    client: WordPressClient,
    article: ParsedArticle,
    input_root: Path,
    timeout: float,
    max_bytes: int,
    cache: dict[str, dict],
) -> tuple[str, int | None]:
    soup = BeautifulSoup(article.content_html, "lxml")
    first_media_id: int | None = None
    for image in soup.find_all("img"):
        source = next(
            (
                str(image.get(attr)).strip()
                for attr in IMAGE_SOURCE_ATTRS
                if image.get(attr)
            ),
            "",
        )
        if not source:
            continue
        try:
            media = cache.get(source)
            if media is None:
                payload = image_bytes(
                    source, article.path, input_root, timeout, max_bytes
                )
                if payload is None:
                    print(f"  [WARN] 找不到本地图片，保留原地址：{source}")
                    continue
                data, filename, mime = payload
                media = client.upload_media(data, filename, mime)
                cache[source] = media
            image["src"] = media["source_url"]
            for attr in IMAGE_SOURCE_ATTRS:
                if attr != "src" and attr in image.attrs:
                    del image.attrs[attr]
            first_media_id = first_media_id or int(media["id"])
        except (OSError, ValueError, requests.RequestException, Sina2WpError) as exc:
            print(f"  [WARN] 图片处理失败，保留原地址：{exc}")
    return str(soup), first_media_id


def list_input_files(indir: Path, pattern: str, offset: int, limit: int) -> list[Path]:
    files = sorted(
        path
        for path in indir.glob(pattern)
        if path.is_file()
        and not path.name.endswith(".utf8.html")
        and "_trash" not in path.parts
    )
    files = files[offset:]
    return files[:limit] if limit else files


def main() -> int:
    parser = argparse.ArgumentParser(description="预览或导入新浪博客 HTML 到 WordPress")
    parser.add_argument("--indir", help="包含本地 HTML 的目录")
    parser.add_argument("--pattern", default="blog_*.html")
    parser.add_argument("--offset", type=int, default=0)
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument(
        "--fallback-date", help="无法识别日期时使用，例如 2010-05-27 09:53"
    )
    parser.add_argument("--mode", choices=("classic", "blocks"), default="classic")
    parser.add_argument("--status", choices=("draft", "publish"), default="draft")
    parser.add_argument(
        "--apply", action="store_true", help="实际写入 WordPress；不加时仅预演"
    )
    parser.add_argument(
        "--confirm-publish",
        action="store_true",
        help="与 --status publish 同用，确认立即公开",
    )
    parser.add_argument("--config", help="本地 WordPress 配置文件；不得提交到 Git")
    parser.add_argument(
        "--check-auth",
        action="store_true",
        help="只验证 WordPress REST API 凭据，不写入内容",
    )
    parser.add_argument("--comments", choices=("open", "closed"), default="closed")
    parser.add_argument("--pings", choices=("open", "closed"), default="closed")
    parser.add_argument("--featured-first-image", action="store_true")
    parser.add_argument("--delay", type=float, default=0.8)
    parser.add_argument("--timeout", type=float, default=60.0)
    parser.add_argument("--max-image-mib", type=float, default=20.0)
    parser.add_argument("--report", help="可选 JSON 报告路径")
    args = parser.parse_args()

    if args.check_auth:
        try:
            config = load_wp_config(args.config)
            WordPressClient(config, args.timeout).verify()
            print("[OK] WordPress REST API 身份验证成功；未写入任何内容。")
            return 0
        except (Sina2WpError, requests.RequestException) as exc:
            print(f"[FATAL] {exc}", file=sys.stderr)
            return 2

    if args.apply and args.status == "publish" and not args.confirm_publish:
        print(
            "[FATAL] 立即公开需要同时提供 --confirm-publish。建议先保持默认草稿。",
            file=sys.stderr,
        )
        return 2
    if not args.indir:
        print("[FATAL] 预演或导入时必须提供 --indir。", file=sys.stderr)
        return 2
    indir = Path(args.indir).expanduser().resolve()
    if not indir.is_dir():
        print(f"[FATAL] 输入目录不存在：{indir}", file=sys.stderr)
        return 2
    fallback = parse_datetime_candidate(args.fallback_date or "")
    files = list_input_files(indir, args.pattern, args.offset, args.limit)
    print(
        f"[INFO] 待处理 {len(files)} 篇；{'实际写入' if args.apply else '安全预演'}；状态={args.status}"
    )

    client: WordPressClient | None = None
    category_id: int | None = None
    config: dict[str, str] | None = None
    if args.apply:
        try:
            config = load_wp_config(args.config)
            client = WordPressClient(config, args.timeout)
            client.verify()
            category_id = client.ensure_category(
                config["DEFAULT_CATEGORY_SLUG"], config["DEFAULT_CATEGORY_NAME"]
            )
            print("[AUTH] WordPress REST API 身份验证成功。")
        except (Sina2WpError, requests.RequestException) as exc:
            print(f"[FATAL] {exc}", file=sys.stderr)
            return 2

    report: list[dict] = []
    media_cache: dict[str, dict] = {}
    failures = 0
    for position, path in enumerate(files, 1):
        try:
            article = parse_article(path, fallback)
            if article.published is None:
                raise Sina2WpError(
                    "无法识别原始发布时间；请检查 HTML 或提供 --fallback-date。"
                )
            slug = title_slug(article.title, article.published)
            record = {
                "file": path.name,
                "title": article.title,
                "date": article.published.isoformat(),
                "slug": slug,
                "tags": article.tags,
                "result": "preview",
            }
            print(
                f"[{position}/{len(files)}] {article.title} | {article.published:%Y-%m-%d %H:%M:%S} | {slug}"
            )
            if client is not None:
                if client.post_exists(slug):
                    record["result"] = "skipped-existing"
                    print("  [SKIP] WordPress 已存在相同 slug。")
                else:
                    content, first_media_id = upload_and_rewrite_images(
                        client,
                        article,
                        indir,
                        args.timeout,
                        int(args.max_image_mib * 1024 * 1024),
                        media_cache,
                    )
                    tag_ids = [client.ensure_tag(name) for name in article.tags]
                    if args.mode == "blocks":
                        content = f"<!-- wp:html -->\n{content}\n<!-- /wp:html -->"
                    payload = {
                        "title": article.title,
                        "content": content,
                        "status": args.status,
                        "date": article.published.strftime("%Y-%m-%dT%H:%M:%S"),
                        "slug": slug,
                        "categories": [category_id],
                        "tags": tag_ids,
                        "comment_status": args.comments,
                        "ping_status": args.pings,
                    }
                    if args.featured_first_image and first_media_id:
                        payload["featured_media"] = first_media_id
                    created = client.post_json("/wp-json/wp/v2/posts", payload)
                    record.update(
                        {
                            "result": "created",
                            "post_id": created.get("id"),
                            "link": created.get("link"),
                        }
                    )
                    print(f"  [OK] WordPress ID={created.get('id')} 状态={args.status}")
                    time.sleep(max(0.0, args.delay))
            report.append(record)
        except (OSError, ValueError, requests.RequestException, Sina2WpError) as exc:
            failures += 1
            report.append({"file": path.name, "result": "error", "error": str(exc)})
            print(f"  [ERROR] {path.name}：{exc}", file=sys.stderr)

    if args.report:
        target = Path(args.report).expanduser().resolve()
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        print(f"[REPORT] {target}")
    print(f"[DONE] 成功/跳过 {len(report) - failures}，失败 {failures}。")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
