from __future__ import annotations

import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from find_hidden import find_hidden
from sina2wp_common import (
    Sina2WpError,
    article_id_from_url,
    deduplicate,
    looks_like_article,
    looks_like_login_page,
    parse_article_metadata,
    parse_cookie_string,
    validate_sina_article_url,
)
from wp_import import is_safe_remote_url, list_input_files, parse_article, title_slug


class CommonTests(unittest.TestCase):
    def test_cookie_parser_preserves_equals_in_value(self):
        self.assertEqual(
            parse_cookie_string("a=1; session=opaque==; empty="),
            {"a": "1", "session": "opaque==", "empty": ""},
        )

    def test_article_url_is_restricted_to_sina(self):
        url = "https://blog.sina.com.cn/s/blog_5881300c010002mc.html"
        self.assertEqual(
            article_id_from_url(validate_sina_article_url(url)), "blog_5881300c010002mc"
        )
        with self.assertRaises(Sina2WpError):
            validate_sina_article_url(
                "https://example.com/s/blog_5881300c010002mc.html"
            )

    def test_metadata_decodes_gb18030(self):
        html = '<html><meta charset="gb2312"><h2 class="titName">中文标题</h2><div class="articalContent">正文 (2012-05-06 07:08:09)</div></html>'
        metadata = parse_article_metadata(
            html.encode("gb18030"), "text/html; charset=gb2312"
        )
        self.assertEqual(metadata["title"], "中文标题")
        self.assertEqual(metadata["date"], "2012-05-06 07:08:09")

    def test_login_and_article_detection(self):
        self.assertTrue(looks_like_login_page("https://passport.sina.com.cn/login", ""))
        self.assertTrue(looks_like_article('<div class="articalContent">正文</div>'))
        self.assertFalse(looks_like_article("<html><title>error</title></html>"))

    def test_deduplicate_keeps_first_item(self):
        data = [{"id": "a", "v": 1}, {"id": "a", "v": 2}, {"id": "b", "v": 3}, {"v": 4}]
        self.assertEqual(deduplicate(data), [{"id": "a", "v": 1}, {"id": "b", "v": 3}])


class HiddenTests(unittest.TestCase):
    def test_find_hidden_normalizes_old_field_names(self):
        public = [{"id": "a"}]
        owner = [{"article_id": "a"}, {"aid": "b", "title": "仅本人可见"}]
        result = find_hidden(public, owner)
        self.assertEqual([item["id"] for item in result], ["b"])


class WordPressParsingTests(unittest.TestCase):
    def test_parse_legacy_article(self):
        html = """
        <html><head><meta charset="utf-8"><meta name="keywords" content="童书, 阅读"></head>
        <body><h2 class="titName"> 示例标题 </h2><span class="time">(2011-06-23 23:24:00)</span>
        <div class="articalContent"><p>正文</p><script>alert(1)</script></div></body></html>
        """
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "blog_test.html"
            path.write_text(html, encoding="utf-8")
            article = parse_article(path)
        self.assertEqual(article.title, "示例标题")
        self.assertEqual(
            article.published.strftime("%Y-%m-%d %H:%M:%S"), "2011-06-23 23:24:00"
        )
        self.assertNotIn("alert(1)", article.content_html)
        self.assertEqual(article.tags, ["童书", "阅读"])

    def test_slug_contains_date(self):
        value = title_slug(
            "示例标题", datetime(2011, 6, 23, tzinfo=ZoneInfo("Asia/Shanghai"))
        )
        self.assertIn("_20110623_", value)

    def test_slug_avoids_same_prefix_same_day_collision(self):
        when = datetime(2011, 6, 23, tzinfo=ZoneInfo("Asia/Shanghai"))
        self.assertNotEqual(
            title_slug("[书摘]文章甲", when), title_slug("[书摘]文章乙", when)
        )

    def test_private_network_image_is_rejected(self):
        self.assertFalse(is_safe_remote_url("http://127.0.0.1/image.jpg"))

    def test_input_listing_ignores_utf8_preview_and_trash(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "blog_a.html").write_text("a", encoding="utf-8")
            (root / "blog_a.utf8.html").write_text("a", encoding="utf-8")
            files = list_input_files(root, "blog_*.html", 0, 0)
            self.assertEqual([path.name for path in files], ["blog_a.html"])


if __name__ == "__main__":
    unittest.main()
