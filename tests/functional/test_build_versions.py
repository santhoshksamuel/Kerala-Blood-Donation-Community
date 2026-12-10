"""scripts/build_frontend.py adds ?v=<hash> to CSS and JS links so browsers load new files."""
from __future__ import annotations

import importlib.util
import re
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "build_frontend.py"
spec = importlib.util.spec_from_file_location("build_frontend", SCRIPT)
bf = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bf)

PAGE = ('<link rel="stylesheet" href="/css/home.css">\n'
        '<script type="module" src="/js/pages/home.js"></script>\n'
        '<a href="/pages/search.html">Search</a><img src="/assets/logo.svg">\n')


class VersionTagTests(unittest.TestCase):
    def build(self, css: str) -> tuple[str, str]:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "css").mkdir()
            (root / "css" / "home.css").write_text(css, encoding="utf-8")
            (root / "index.html").write_text(PAGE, encoding="utf-8")
            version = bf.add_version_tags(root)
            return version, (root / "index.html").read_text(encoding="utf-8")

    def test_css_and_js_links_get_the_version(self):
        version, html = self.build("a{}")
        self.assertRegex(version, r"^[0-9a-f]{10}$")
        self.assertIn(f'href="/css/home.css?v={version}"', html)
        self.assertIn(f'src="/js/pages/home.js?v={version}"', html)

    def test_page_links_and_images_are_left_alone(self):
        _, html = self.build("a{}")
        self.assertIn('href="/pages/search.html"', html)
        self.assertIn('src="/assets/logo.svg"', html)
        self.assertEqual(len(re.findall(r"\?v=", html)), 2)

    def test_version_changes_when_a_stylesheet_changes(self):
        first, _ = self.build("a{}")
        second, _ = self.build("a{color:red}")
        again, _ = self.build("a{}")
        self.assertNotEqual(first, second)
        self.assertEqual(first, again)


if __name__ == "__main__":
    unittest.main()
