# -*- coding: utf-8 -*-
"""每日复盘目录条须贴合作战板，禁止白底浅字。"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANALYSIS_CSS = (ROOT / "frontend" / "css" / "analysis.css").read_text(encoding="utf-8")
ANALYSIS_OPS = (ROOT / "frontend" / "css" / "analysis-ops.css").read_text(encoding="utf-8")
SURFACES = (ROOT / "frontend" / "css" / "ops-surfaces.css").read_text(encoding="utf-8")
HTML = (ROOT / "frontend" / "analysis.html").read_text(encoding="utf-8")


def _block(css: str, selector: str) -> str:
    idx = css.find(selector)
    assert idx >= 0, f"缺少选择器 {selector}"
    start = css.find("{", idx)
    end = css.find("}", start)
    assert start >= 0 and end > start, f"{selector} 规则不完整"
    return css[start + 1 : end]


def test_dr_toc_base_not_white_paste():
    block = _block(ANALYSIS_CSS, ".dr-toc {")
    assert "rgba(255, 255, 255" not in block
    assert "#fff" not in block.lower()
    assert "backdrop-filter" not in block
    link = _block(ANALYSIS_CSS, ".dr-toc a {")
    assert "#f8fafc" not in link
    assert "#475569" not in link


def test_dr_toc_ops_override_readable():
    css = ANALYSIS_OPS + "\n" + SURFACES
    assert "body.ops-map" in css and ".dr-toc" in css
    assert "body.ops-map .dr-toc" in SURFACES or 'body.ops-map[data-channel="analyze"] .dr-toc' in ANALYSIS_OPS
    toc = _block(SURFACES, "body.ops-map .dr-toc {") if "body.ops-map .dr-toc {" in SURFACES else _block(
        ANALYSIS_OPS, 'body.ops-map[data-channel="analyze"] .dr-toc {'
    )
    assert "var(--ops-ground-elevated)" in toc or "var(--ops-surface)" in toc
    assert "!important" in toc
    link_sel = "body.ops-map .dr-toc a"
    assert link_sel in SURFACES or 'body.ops-map[data-channel="analyze"] .dr-toc a' in ANALYSIS_OPS
    hover_src = SURFACES if link_sel in SURFACES else ANALYSIS_OPS
    assert "var(--ops-gold)" in hover_src
    assert "var(--ops-focus)" in hover_src


def test_analysis_html_bumps_review_css():
    assert "css/analysis.css?v=20261223-dr-toc" in HTML
    assert "css/analysis-ops.css?v=20261223-dr-toc" in HTML
    assert "css/ops-surfaces.css?v=20261223-dr-toc" in HTML


if __name__ == "__main__":
    test_dr_toc_base_not_white_paste()
    test_dr_toc_ops_override_readable()
    test_analysis_html_bumps_review_css()
    print("test_daily_review_toc_ops: ok")
