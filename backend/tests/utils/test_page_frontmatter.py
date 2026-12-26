"""Reading page metadata from the YAML header and editing it in place."""

import json
from pathlib import Path

from backend.utils.frontmatter_header import edit_header, header_span
from backend.utils.page_frontmatter import parse_page_frontmatter, public_page_body


class TestParse:
    def test_pages_without_frontmatter_pass_through_unchanged(self) -> None:
        body = "# Heading\n\nFirst paragraph.\n"

        result = parse_page_frontmatter(body)

        assert result.has_frontmatter is False
        assert result.body == body
        assert result.page_type is None
        assert result.tags is None

    def test_thematic_break_at_start_is_not_treated_as_frontmatter(self) -> None:
        # `---` followed by a heading, no closing `---`, must remain in body.
        body = "---\n# Real heading\n\nBody."

        result = parse_page_frontmatter(body)

        assert result.has_frontmatter is False
        assert result.body == body

    def test_inline_tags_parsed(self) -> None:
        body = (
            "---\n"
            "title: T\n"
            "slug: t\n"
            "type: decision\n"
            "tags: [alpha, beta]\n"
            'aliases: ["Launch Plan", "Release Brief"]\n'
            "---\n"
            "Body."
        )

        result = parse_page_frontmatter(body)

        assert result.has_frontmatter is True
        assert result.page_type == "decision"
        assert result.tags == ["alpha", "beta"]
        assert result.aliases == ["Launch Plan", "Release Brief"]
        assert result.body == "Body."

    def test_block_lists_parsed(self) -> None:
        body = (
            "---\n"
            "title: T\n"
            "slug: t\n"
            "type: overview\n"
            "tags:\n"
            "  - alpha\n"
            "  - beta\n"
            "aliases:\n"
            "  - Launch Plan\n"
            "  - release brief\n"
            "---\n"
            "Body."
        )

        result = parse_page_frontmatter(body)

        assert result.tags == ["alpha", "beta"]
        assert result.aliases == ["Launch Plan", "release brief"]
        assert result.body == "Body."

    def test_type_is_free_text_and_a_number_is_ignored(self) -> None:
        saved = edit_header("Body", {"type": "Q&A: draft"})
        free = parse_page_frontmatter(saved)
        assert (free.page_type, free.type_ignored) == ("Q&A: draft", False)
        number = parse_page_frontmatter("---\ntype: 2026\n---\n")
        assert (number.page_type, number.type_ignored) == (None, True)


class TestEdit:
    def test_an_edit_keeps_every_other_key_and_all_comments(self) -> None:
        # The browser writes the same results: pageFrontmatter.test.ts.
        cases = json.loads(Path("shared/fixtures/header_edits.json").read_text())
        for case in cases:
            assert edit_header(case["document"], case["changes"]) == case["expected"]

    def test_prose_between_rules_is_body_but_never_public(self) -> None:
        prose = "---\nA sentence.\n---\nBody.\n"
        assert header_span(prose) is None
        assert public_page_body(prose) == "Body.\n"


class TestScalars:
    def test_parses_legacy_json_escaped_unicode_scalars(self) -> None:
        markdown = "\n".join(
            [
                "---",
                r'tags: ["\ud55c\uae00\ud0dc\uadf8"]',
                r'aliases: ["\uacbd\ub85c\\docs"]',
                "---",
                "",
                "Body.",
            ]
        )

        parsed = parse_page_frontmatter(markdown)

        assert parsed.tags == ["한글태그"]
        assert parsed.aliases == ["경로\\docs"]
