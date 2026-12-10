"""Unit tests for agy_env_doctor.jsonc."""

from __future__ import annotations

import json
import unittest

import _bootstrap  # noqa: F401
from agy_env_doctor.jsonc import loads_jsonc, strip_jsonc


class TestJsonc(unittest.TestCase):
    def test_line_and_block_comments_and_trailing_commas(self) -> None:
        raw = """\ufeff{
  // Top-level comment
  "name": "demo",
  /* Multi-line
     block comment */
  "items": [
    1,
    2, // inline comment
  ],
} // EOF comment without newline"""
        parsed = loads_jsonc(raw)
        self.assertEqual(parsed, {"name": "demo", "items": [1, 2]})

    def test_preserves_urls_globs_and_escaped_backslashes_in_strings(self) -> None:
        raw = r'''{
  "url": "https://example.com/a//b/*not-a-comment*/",
  "glob": "**/lib/**/*.dart",
  "winPath": "C:\\Users\\demo\\",
  "quote": "say \"hello // world\"",
}'''
        parsed = loads_jsonc(raw)
        self.assertEqual(parsed["url"], "https://example.com/a//b/*not-a-comment*/")
        self.assertEqual(parsed["glob"], "**/lib/**/*.dart")
        self.assertEqual(parsed["winPath"], "C:\\Users\\demo\\")
        self.assertEqual(parsed["quote"], 'say "hello // world"')

    def test_block_comment_is_non_nested(self) -> None:
        raw = '{\n/* outer /* inner */ "a": 1\n}'
        self.assertEqual(loads_jsonc(raw), {"a": 1})

    def test_trailing_comma_separated_by_comment(self) -> None:
        raw = '{\n  "a": 1, /* trailing comment */\n}'
        self.assertEqual(loads_jsonc(raw), {"a": 1})

    def test_preserves_line_numbers_on_syntax_error(self) -> None:
        raw = "{\n/* line 2\nline 3\nline 4 */\n\"ok\": 1,\n\"bad\": }\n"
        with self.assertRaises(json.JSONDecodeError) as ctx:
            loads_jsonc(raw)
        self.assertEqual(ctx.exception.lineno, 6)

    def test_unterminated_block_comment_raises(self) -> None:
        raw = '{\n  "a": 1\n  /* unterminated'
        with self.assertRaises(json.JSONDecodeError) as ctx:
            strip_jsonc(raw)
        self.assertEqual(ctx.exception.lineno, 3)

    def test_rejects_lone_commas_and_preserves_token_boundaries_across_block_comments(self) -> None:
        for invalid in ("[,]", "{,}", "[1,,]", "[1/*comment*/2]"):
            with self.assertRaises(json.JSONDecodeError, msg=f"Should reject {invalid}"):
                loads_jsonc(invalid)


if __name__ == "__main__":
    unittest.main()
