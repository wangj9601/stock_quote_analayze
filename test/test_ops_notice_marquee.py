# -*- coding: utf-8 -*-
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HEADER_HTML = (ROOT / "frontend" / "components" / "header.html").read_text(encoding="utf-8")
HEADER_JS = (ROOT / "frontend" / "components" / "header.js").read_text(encoding="utf-8")


def test_notice_marquee_keeps_scrolling_while_pointer_is_on_bar():
    assert ".ops-notice-track.is-scrolling" in HEADER_HTML
    assert "ops-notice-marquee" in HEADER_HTML
    assert ".ops-notice-track:hover" not in HEADER_HTML
    assert ".ops-notice-track:focus-within" not in HEADER_HTML
    assert "animation-play-state: paused" not in HEADER_HTML


def test_header_html_fetch_busts_notice_style_cache():
    assert "components/header.html?v=20261221-notice-scroll" in HEADER_JS
