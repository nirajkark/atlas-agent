"""Tests for `tdaq_guardrails.text_hygiene` and integration with `input_gates`."""

from __future__ import annotations

from tdaq_guardrails import input_gates, text_hygiene


def test_normalize_user_text_line_endings_and_unicode_spaces():
    raw = "Was ATLAS running\r\nat 08:00\u00a0UTC\rfrom\u200708:00\u2009to\u202f09:00\u200b?\ufeff"
    cleaned = text_hygiene.normalize_user_text(raw)
    assert cleaned == "Was ATLAS running\nat 08:00 UTC\nfrom 08:00 to 09:00 ? "
    assert "\r" not in cleaned
    assert "\n" in cleaned


def test_normalize_user_text_apostrophes_and_dashes_and_minus():
    raw = (
        "Check ATLAS\u2019s state\u2018s \u02bcrate\u2032 from "
        "2025\u201010\u201120T08:00\u221202:00 \u2012 \u2013 \u2014 \u2015 end"
    )
    cleaned = text_hygiene.normalize_user_text(raw)
    assert cleaned == "Check ATLAS's state's 'rate' from 2025-10-20T08:00-02:00 - - - - end"


def test_normalize_user_text_preserves_possessives_case_newlines_and_markdown_pipes():
    raw = (
        "| Run | State | Partition\u2019s Rate |\r\n"
        "| --- | ----- | ---------------- |\r\n"
        "| 512345 | RUNNING | ATLAS\u2019s 92.3\u00a0kHz |\n\n"
        "Preserve   UPPERCASE\nand blank lines."
    )
    cleaned = text_hygiene.normalize_user_text(raw)
    assert cleaned == (
        "| Run | State | Partition's Rate |\n"
        "| --- | ----- | ---------------- |\n"
        "| 512345 | RUNNING | ATLAS's 92.3 kHz |\n\n"
        "Preserve   UPPERCASE\nand blank lines."
    )


def test_normalize_user_text_integrates_with_input_gates():
    # Unicode minus in UTC offset (-02:00) and NBSP before UTC must satisfy timezone gate.
    q_offset = text_hygiene.normalize_user_text("State at 2025-10-20T08:00\u221202:00?")
    assert input_gates.missing_timezone_gate(q_offset, []) is None

    q_nbsp_utc = text_hygiene.normalize_user_text("Was ATLAS running at 08:00\u00a0UTC?")
    assert input_gates.missing_timezone_gate(q_nbsp_utc, []) is None

    # Bare clock time with Unicode en-dash still triggers the timezone gate.
    q_bare = text_hygiene.normalize_user_text("Transitions from 08:00\u201310:00 on 2025-10-20")
    assert input_gates.missing_timezone_gate(q_bare, []) == (
        "timezone_gate",
        input_gates.TIMEZONE_GATE_REPLY,
    )

    # Pasted Markdown table with CRLF and BOM is still detected as a pasted table.
    table = (
        "\ufeff| 4 | 2025\u201007\u201011 22:39:23 CEST | HLTSTOPPED | SFOSTOPPED |\r\n"
        "| 5 | 2025\u201007\u201011 22:39:28 CEST | SFOSTOPPED | GTHSTOPPED |"
    )
    assert input_gates.is_pasted_table(text_hygiene.normalize_user_text(table)) is True


def test_inspect_and_clean_blocks_bidi_tag_block_flood_and_empty_after_strip():
    # BiDi override / isolate -> hard block
    for bad in ("Check ATLAS\u202e status", "Check \u2066ATLAS\u2069"):
        res = text_hygiene.inspect_and_clean_user_text(bad)
        assert res.blocked is True
        assert res.reason == "bidi_override"
        assert res.stripped_count >= 1

    # Unicode Tag-block smuggling (>= 4 tag chars) -> hard block
    smuggled = "Status?" + "".join(chr(0xE0041 + i) for i in range(4))
    res_tag = text_hygiene.inspect_and_clean_user_text(smuggled)
    assert res_tag.blocked is True
    assert res_tag.reason == "unicode_tag_smuggling"
    assert res_tag.stripped_count == 4

    # Invisible char flooding (> 10 chars) -> hard block
    res_flood_abs = text_hygiene.inspect_and_clean_user_text("What is ATLAS state?" + "\u200b" * 11)
    assert res_flood_abs.blocked is True
    assert res_flood_abs.reason == "invisible_char_flood"

    # Invisible char flooding (>= 3 chars and > 10% of raw length) -> hard block
    res_flood_pct = text_hygiene.inspect_and_clean_user_text("ATLAS" + "\u200b" * 3)
    assert res_flood_pct.blocked is True
    assert res_flood_pct.reason == "invisible_char_flood"

    # Reduces to empty/whitespace after stripping invisible/control chars -> hard block
    res_empty = text_hygiene.inspect_and_clean_user_text("\ufeff\u200b   ")
    assert res_empty.blocked is True
    assert res_empty.reason == "empty_after_strip"


def test_inspect_and_clean_silently_strips_benign_zwsp_so_timezone_gate_fires():
    # Stray BOM and ZWSP splitting a bare clock time: 08\u200b:00 -> 08:00
    raw = "\ufeffWas ATLAS running at 08\u200b:00 on 2025\u201310\u201320?"
    res = text_hygiene.inspect_and_clean_user_text(raw)
    assert res.blocked is False
    assert res.reason is None
    assert res.stripped_count == 2
    assert res.cleaned == "Was ATLAS running at 08:00 on 2025-10-20?"
    assert input_gates.missing_timezone_gate(res.cleaned, []) == (
        "timezone_gate",
        input_gates.TIMEZONE_GATE_REPLY,
    )
