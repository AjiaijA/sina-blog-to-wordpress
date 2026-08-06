"""Shared helpers for the Sina Blog to WordPress tools."""

from __future__ import annotations

import json
import os
import re
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlparse

from bs4 import BeautifulSoup

ARTICLE_RE = re.compile(r"/s/(blog_[0-9a-z]+)\.html", re.IGNORECASE)
META_CHARSET_RE = re.compile(rb"<meta[^>]+charset=[\"']?([\w\-]+)", re.IGNORECASE)
META_CTYPE_RE = re.compile(rb"content=[\"'][^\"']*charset=([\w\-]+)", re.IGNORECASE)
DATE_RE = re.compile(
    r"\(?\s*(20\d{2}-\d{1,2}-\d{1,2}\s+\d{1,2}:\d{2}(?::\d{2})?)\s*\)?"
)
TITLE_SELECTORS = ("#blogh2Title", ".titName", "h2.titName", "h1", "h2", "title")
CONTENT_SELECTORS = (
    ".articalContent",
    "#articlebody",
    "article",
    ".entry-content",
    "#content",
)


class Sina2WpError(RuntimeError):
    """User-facing error raised by the command-line tools."""


def configure_console() -> None:
    """Prefer UTF-8 output on Windows while remaining safe when redirected."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(
                encoding="utf-8", errors="backslashreplace", line_buffering=True
            )
        except (AttributeError, ValueError):
            pass


configure_console()


def validate_uid(uid: str) -> str:
    uid = (uid or "").strip()
    if not re.fullmatch(r"\d{5,20}", uid):
        raise Sina2WpError("新浪 UID 应为 5–20 位数字。")
    return uid


def validate_sina_article_url(url: str) -> str:
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or parsed.hostname not in {
        "blog.sina.com.cn",
        "blog.sina.cn",
    }:
        raise Sina2WpError(f"拒绝下载非新浪博客地址：{url}")
    if not ARTICLE_RE.search(parsed.path):
        raise Sina2WpError(f"不是可识别的新浪博客文章地址：{url}")
    return url


def article_id_from_url(url: str) -> str:
    match = ARTICLE_RE.search(url)
    if not match:
        raise Sina2WpError(f"无法从地址提取文章 ID：{url}")
    return match.group(1).lower()


def parse_cookie_string(cookie_string: str | None) -> dict[str, str]:
    cookies: dict[str, str] = {}
    for part in (cookie_string or "").split(";"):
        part = part.strip()
        if not part or "=" not in part:
            continue
        key, value = part.split("=", 1)
        key = key.strip()
        if key:
            cookies[key] = value.strip()
    return cookies


def load_cookie(
    cookie_file: str | None, cookie_env: str | None
) -> dict[str, str] | None:
    raw = ""
    if cookie_file:
        path = Path(cookie_file).expanduser().resolve()
        if not path.is_file():
            raise Sina2WpError(f"Cookie 文件不存在：{path}")
        raw = path.read_text(encoding="utf-8-sig").strip()
    elif cookie_env:
        raw = os.getenv(cookie_env, "").strip()
    if not raw:
        return None
    cookies = parse_cookie_string(raw)
    if not cookies:
        raise Sina2WpError("Cookie 内容为空或格式不正确。")
    return cookies


def detect_encoding(data: bytes, content_type: str | None = None) -> str:
    if content_type:
        match = re.search(r"charset=([\w\-]+)", content_type, re.IGNORECASE)
        if match:
            return match.group(1).lower()
    if data.startswith(b"\xef\xbb\xbf"):
        return "utf-8-sig"
    if data.startswith(b"\xff\xfe"):
        return "utf-16le"
    if data.startswith(b"\xfe\xff"):
        return "utf-16be"
    head = data[:4096]
    match = META_CHARSET_RE.search(head) or META_CTYPE_RE.search(head)
    if match:
        return match.group(1).decode("ascii", "ignore").lower()
    return "utf-8"


def decode_html(data: bytes, content_type: str | None = None) -> tuple[str, str]:
    encoding = detect_encoding(data, content_type)
    aliases = {"gb2312": "gb18030", "gbk": "gb18030"}
    encoding = aliases.get(encoding, encoding)
    try:
        return data.decode(encoding, errors="replace"), encoding
    except LookupError:
        return data.decode("utf-8", errors="replace"), "utf-8"


def parse_article_metadata(
    data: bytes, content_type: str | None = None
) -> dict[str, str]:
    text, encoding = decode_html(data, content_type)
    soup = BeautifulSoup(text, "lxml")
    title = ""
    for selector in TITLE_SELECTORS:
        node = soup.select_one(selector)
        if node and node.get_text(" ", strip=True):
            title = node.get_text(" ", strip=True)
            break
    date_match = DATE_RE.search(soup.get_text(" ", strip=True))
    return {
        "encoding": encoding,
        "title": title,
        "date": date_match.group(1) if date_match else "",
    }


def looks_like_login_page(final_url: str, html_text: str) -> bool:
    url = final_url.lower()
    head = html_text[:12000].lower()
    return any(token in url for token in ("passport.sina", "login.sina")) or any(
        token in head
        for token in (
            "新浪通行证",
            "weibo.com/login",
            "passport.weibo",
            "passport.sina",
        )
    )


def looks_like_article(html_text: str) -> bool:
    soup = BeautifulSoup(html_text, "lxml")
    return any(soup.select_one(selector) is not None for selector in CONTENT_SELECTORS)


def load_index(path: str | Path) -> list[dict]:
    source = Path(path)
    try:
        data = json.loads(source.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        raise Sina2WpError(f"无法读取索引 {source}：{exc}") from exc
    if not isinstance(data, list):
        raise Sina2WpError(f"索引顶层必须是 JSON 数组：{source}")
    return [item for item in data if isinstance(item, dict)]


def normalized_index_item(item: dict) -> dict[str, str]:
    return {
        "id": str(
            item.get("id") or item.get("aid") or item.get("article_id") or ""
        ).strip(),
        "url": str(item.get("url") or "").strip(),
        "filename": str(item.get("filename") or "").strip(),
        "title_guess": str(item.get("title_guess") or item.get("title") or "").strip(),
        "date_guess": str(item.get("date_guess") or item.get("date") or "").strip(),
    }


def deduplicate(items: list[dict], key: str = "id") -> list[dict]:
    seen: set[str] = set()
    result: list[dict] = []
    for item in items:
        value = str(item.get(key) or "").strip()
        if not value or value in seen:
            continue
        seen.add(value)
        result.append(item)
    return result


def atomic_write_json(path: str | Path, data: object) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    handle, temp_name = tempfile.mkstemp(
        prefix=target.name + ".", suffix=".tmp", dir=target.parent
    )
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(data, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
        os.replace(temp_name, target)
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)
