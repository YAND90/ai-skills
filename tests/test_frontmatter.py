"""Unit tests for agy_env_doctor.frontmatter."""

from __future__ import annotations

import unittest
from pathlib import Path

import _bootstrap  # noqa: F401
from agy_env_doctor.frontmatter import parse_frontmatter


class TestFrontmatter(unittest.TestCase):
    def test_no_frontmatter(self) -> None:
        res = parse_frontmatter("# Heading\nBody text")
        self.assertFalse(res.has_frontmatter)
        self.assertIsNone(res.error)
        self.assertEqual(res.body, "# Heading\nBody text")

    def test_folded_block_scalar_and_nested_metadata_do_not_collide(self) -> None:
        text = (
            "\ufeff---\r\n"
            "name: my-skill\r\n"
            "description: >-\r\n"
            "  First line with: colon\r\n"
            "  - SQL: SELECT * FROM t\r\n"
            "  Second line.\r\n"
            "metadata:\r\n"
            "  name: should-not-overwrite-top-level\r\n"
            "  version: v1\r\n"
            "  publisher: google\r\n"
            "---\r\n"
            "# Body\r\n"
            "--- not a closing fence\r\n"
        )
        res = parse_frontmatter(text)
        self.assertTrue(res.has_frontmatter)
        self.assertIsNone(res.error)
        self.assertEqual(res.data["name"], "my-skill")
        self.assertIn("First line with: colon", res.data["description"])
        self.assertIn("- SQL: SELECT * FROM t", res.data["description"])
        self.assertIsInstance(res.data["metadata"], dict)
        self.assertEqual(res.data["metadata"]["version"], "v1")
        self.assertIn("# Body", res.body)

    def test_literal_block_scalar_and_inline_list_and_quotes(self) -> None:
        text = (
            "---\n"
            'name: "quoted:name"\n'
            "trigger: glob # inline comment\n"
            'globs: ["**/lib/**/*.dart", "**/*.ts"]\n'
            "notes: |\n"
            "  line one\n"
            "  - bullet: value\n"
            "...\n"
            "Body\n"
        )
        res = parse_frontmatter(text)
        self.assertIsNone(res.error)
        self.assertEqual(res.data["name"], "quoted:name")
        self.assertEqual(res.data["trigger"], "glob")
        self.assertEqual(res.data["globs"], ["**/lib/**/*.dart", "**/*.ts"])
        self.assertEqual(res.data["notes"], "line one\n- bullet: value\n")

    def test_unterminated_frontmatter_returns_error(self) -> None:
        res = parse_frontmatter("---\nname: broken\ndescription: oops\n")
        self.assertTrue(res.has_frontmatter)
        self.assertIsNotNone(res.error)

    def test_malformed_top_level_line_returns_error(self) -> None:
        res = parse_frontmatter("---\nnot a yaml mapping line\n---\nBody")
        self.assertTrue(res.has_frontmatter)
        self.assertIsNotNone(res.error)

    def test_double_quoted_backslash_n_tab_indent_parent_comment_and_indented_top_level(self) -> None:
        text = (
            "---\n"
            r'path: "C:\\new\\test"' + "\n"
            'mixed: "a" and "b"\n'
            "metadata: # comment after parent key\n"
            "  author: google\n"
            "notes: |\n"
            "\tfoo\n"
            "\tbar\n"
            "---\n"
            "Body\n"
        )
        res = parse_frontmatter(text)
        self.assertIsNone(res.error)
        self.assertEqual(res.data["path"], r"C:\new\test")
        self.assertEqual(res.data["mixed"], '"a" and "b"')
        self.assertEqual(res.data["metadata"], {"author": "google"})
        self.assertEqual(res.data["notes"], "foo\nbar\n")

        bad_indent = parse_frontmatter("---\n  name: indented\n---\nBody")
        self.assertIsNotNone(bad_indent.error)

    def test_multiline_quoted_scalar_spanning_blank_lines(self) -> None:
        text = (
            "---\n"
            "name: composer\n"
            "description: 'Line one\n"
            "  line two.\n"
            "\n"
            "  '\n"
            "---\n"
            "# Body\n"
        )
        res = parse_frontmatter(text)
        self.assertIsNone(res.error)
        self.assertEqual(res.data["name"], "composer")
        self.assertIn("Line one", res.data["description"])
        self.assertIn("line two.", res.data["description"])

    def test_live_installed_skills_parse_cleanly(self) -> None:
        plugins_dir = Path.home() / ".gemini" / "config" / "plugins"
        if not plugins_dir.is_dir():
            self.skipTest("No local installed plugins directory.")
        skill_files = list(plugins_dir.glob("**/SKILL.md"))
        self.assertGreater(len(skill_files), 0)
        for sf in skill_files:
            res = parse_frontmatter(sf.read_text(encoding="utf-8-sig", errors="replace"))
            self.assertIsNone(res.error, f"Frontmatter parse failed on {sf}: {res.error}")
            self.assertTrue(res.has_frontmatter, f"Missing frontmatter on {sf}")
            self.assertTrue(res.data.get("name"), f"Missing name on {sf}")


if __name__ == "__main__":
    unittest.main()
