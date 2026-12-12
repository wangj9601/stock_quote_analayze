# -*- coding: utf-8 -*-
"""形态识别合成 K 线单测。"""

from __future__ import annotations

from datetime import date, timedelta

from backend_core.analysis.chart_patterns.double_extremes import (
    detect_double_bottom_hit,
    detect_double_top_hit,
)
from backend_core.analysis.chart_patterns.engine import (
    detect_all,
    detect_all_counted,
    nms_overlapping_patterns,
    nms_wedge_flag_overlaps,
    normalize_families,
)
from backend_core.analysis.chart_patterns.head_shoulders import detect_head_shoulders
from backend_core.analysis.chart_patterns.pivots import extract_pivot_sequence
from backend_core.analysis.chart_patterns.rules import (
    BREAKOUT_DOWN_MULT,
    BREAKOUT_UP_MULT,
    INVALIDATE_BOTTOM_MULT,
    INVALIDATE_TOP_MULT,
    SLOPE_UNIT_NOTE,
    WEDGE_ENDPOINT_REL_EPS,
    breakout_down,
    breakout_up,
    consolidation_status,
)
from backend_core.analysis.chart_patterns.schema import fmt_px, make_hit
from backend_core.analysis.chart_patterns.scanner import HARD_SCAN_CAP, DEFAULT_SCAN_LIMIT
from backend_core.analysis.chart_patterns.triangles import detect_triangles
from backend_core.analysis.chart_patterns.wedges_flags import (
    detect_wedges,
    wedge_endpoints_direction_ok,
    wedge_slopes_converging,
)


def test_fmt_px_with_and_without_date():
    assert fmt_px("左肩", 44.97, "2026-03-12") == "左肩=44.97(2026-03-12)"
    assert fmt_px("颈线", 40.27, approx=True) == "颈线≈40.27"
    assert fmt_px("L1", 10, None) == "L1=10.00"
    assert fmt_px("L1", 5.7057, "2026-05-22") == "L1=5.71(2026-05-22)"


def test_consolidation_status_bear_flag_up_exit_invalidated():
    """下降旗形预期下破；现价远破上沿 → invalidated，不再形成中。"""
    st, note = consolidation_status(3.86, 3.24, 2.72, expect_down=True)
    assert st == "invalidated"
    assert "向上脱离" in note
    st2, _ = consolidation_status(2.70, 3.24, 2.72, expect_down=True)
    assert st2 == "confirmed"
    st3, _ = consolidation_status(3.00, 3.24, 2.72, expect_down=True)
    assert st3 == "forming"


def _bars_from_closes(closes, start=None):
    d0 = start or date(2024, 1, 2)
    out = []
    for i, c in enumerate(closes):
        c = float(c)
        out.append(
            {
                "date": (d0 + timedelta(days=i)).isoformat(),
                "open": c,
                "high": c * 1.01,
                "low": c * 0.99,
                "close": c,
                "volume": 1_000_000 + i * 1000,
            }
        )
    return out


def test_normalize_families():
    assert normalize_families(None) == {
        "double_extremes",
        "head_shoulders",
        "triangle",
        "wedge_flag",
        "cup_handle",
        "kangaroo_tail",
        "range_box",
    }
    assert normalize_families(["double", "hs"]) == {"double_extremes", "head_shoulders"}
    assert normalize_families(["cup", "cup_with_handle"]) == {"cup_handle"}
    assert normalize_families(["rectangle", "box"]) == {"range_box"}


def test_double_bottom_synthetic():
    # 构造 W：下跌 → L1 → 反弹颈线 → L2 ≈ L1 → 突破
    closes = []
    # 下行
    for i in range(20):
        closes.append(20 - i * 0.3)
    # L1 附近震荡
    base = closes[-1]
    closes.extend([base, base * 0.995, base * 1.002, base])
    # 升至颈线
    for i in range(1, 12):
        closes.append(base * (1 + 0.012 * i))
    neck = closes[-1]
    # 回落 L2
    for i in range(1, 10):
        closes.append(neck * (1 - 0.01 * i))
    # 贴近 L1
    closes.extend([base * 1.01, base * 0.998, base * 1.005])
    # 突破颈线
    for i in range(1, 8):
        closes.append(neck * (1 + 0.01 * i))

    bars = _bars_from_closes(closes)
    # 放宽局部窗口便于合成数据命中
    hit = detect_double_bottom_hit(
        bars,
        pattern_cfg={
            "lookback_days": 200,
            "swing_left": 2,
            "swing_right": 2,
            "min_trough_gap_bars": 5,
            "max_trough_gap_bars": 80,  # 合成序列跨度宽松，显式覆盖默认 50
            "trough_tol_pct": 0.05,
            "min_rise_to_neck_pct": 0.03,
            "max_rise_to_neck_pct": 0.5,  # 合成深度可能偏大，显式放宽
        },
    )
    assert hit is not None
    assert hit["pattern_type"] == "double_bottom"
    assert hit["status"] in ("forming", "confirmed")
    assert hit["key_levels"].get("neckline")
    assert hit.get("formed_at")
    assert len(str(hit["formed_at"])) >= 8
    assert hit.get("key_dates")
    assert any(kd.get("date") for kd in hit["key_dates"])
    for p in hit.get("pivots") or []:
        d = str((p or {}).get("date") or "")[:10]
        if d and (p or {}).get("role") in ("L1", "L2", "neck"):
            assert d in (hit.get("reason") or "")


def test_double_top_synthetic():
    closes = []
    for i in range(15):
        closes.append(10 + i * 0.25)
    peak = closes[-1]
    closes.extend([peak, peak * 1.002, peak * 0.998])
    for i in range(1, 10):
        closes.append(peak * (1 - 0.012 * i))
    trough = closes[-1]
    for i in range(1, 10):
        closes.append(trough * (1 + 0.012 * i))
    closes.extend([peak * 0.99, peak * 1.001, peak * 0.995])
    for i in range(1, 8):
        closes.append(trough * (1 - 0.01 * i))

    bars = _bars_from_closes(closes)
    hit = detect_double_top_hit(
        bars,
        pattern_cfg={
            "lookback_days": 200,
            "swing_left": 2,
            "swing_right": 2,
            "min_trough_gap_bars": 5,
            "max_trough_gap_bars": 80,
            "trough_tol_pct": 0.05,
            "min_rise_to_neck_pct": 0.03,
            "max_rise_to_neck_pct": 0.5,
        },
    )
    # 合成序列未必总命中，但函数应稳定返回 None 或合法 hit
    if hit:
        assert hit["pattern_type"] == "double_top"
        assert "neckline" in hit["key_levels"]


def test_double_top_rejects_too_deep_trough():
    """峰到颈线深度 > max_rise_to_neck_pct 时应硬否决伪双顶。"""
    from backend_core.strategies.double_bottom.detector import detect_double_bottom

    # 明确构造：两底 10，颈线 13 → depth=30% > 15%
    bars = []
    for i in range(8):
        px = 11.0 - i * 0.05
        bars.append({"date": f"2025-01-{i+1:02d}", "high": px + 0.1, "low": px - 0.1, "close": px})
    bars.append({"date": "2025-01-10", "high": 10.3, "low": 10.0, "close": 10.1})  # L1
    for i in range(1, 6):
        px = 10.0 + i * 0.6
        bars.append({"date": f"2025-01-{10+i:02d}", "high": px + 0.1, "low": px - 0.1, "close": px})
    # neck ~ 13
    for i in range(1, 6):
        px = 13.0 - i * 0.55
        bars.append({"date": f"2025-01-{15+i:02d}", "high": px + 0.1, "low": px - 0.1, "close": px})
    bars.append({"date": "2025-01-25", "high": 10.4, "low": 10.05, "close": 10.2})  # L2
    for i in range(1, 4):
        px = 10.2 + i * 0.3
        bars.append({"date": f"2025-01-{25+i:02d}", "high": px + 0.1, "low": px - 0.1, "close": px})

    cfg_loose = {
        "lookback_days": 80,
        "swing_left": 1,
        "swing_right": 1,
        "min_trough_gap_bars": 4,
        "max_trough_gap_bars": 40,
        "trough_tol_pct": 0.05,
        "min_rise_to_neck_pct": 0.03,
        "max_rise_to_neck_pct": 0.5,
    }
    cfg_strict = {**cfg_loose, "max_rise_to_neck_pct": 0.15}
    assert detect_double_bottom(bars, pattern_cfg=cfg_loose) is not None
    assert detect_double_bottom(bars, pattern_cfg=cfg_strict) is None

    # 双顶镜像：两峰 20，中间谷 14 → (20-14)/20=30%
    top_bars = []
    for i in range(8):
        px = 18.0 + i * 0.1
        top_bars.append({"date": f"2025-02-{i+1:02d}", "high": px + 0.1, "low": px - 0.1, "close": px})
    top_bars.append({"date": "2025-02-10", "high": 20.0, "low": 19.5, "close": 19.8})  # H1
    for i in range(1, 6):
        px = 20.0 - i * 1.1
        top_bars.append({"date": f"2025-02-{10+i:02d}", "high": px + 0.2, "low": px - 0.2, "close": px})
    for i in range(1, 6):
        px = 14.5 + i * 1.0
        top_bars.append({"date": f"2025-02-{15+i:02d}", "high": px + 0.2, "low": px - 0.2, "close": px})
    top_bars.append({"date": "2025-02-25", "high": 20.0, "low": 19.4, "close": 19.7})  # H2
    for i in range(1, 4):
        px = 19.5 - i * 0.4
        top_bars.append({"date": f"2025-02-{25+i:02d}", "high": px + 0.1, "low": px - 0.1, "close": px})

    top_cfg_loose = {
        "lookback_days": 80,
        "swing_left": 1,
        "swing_right": 1,
        "min_trough_gap_bars": 4,
        "max_trough_gap_bars": 40,
        "trough_tol_pct": 0.05,
        "min_rise_to_neck_pct": 0.03,
        "max_rise_to_neck_pct": 0.5,
    }
    top_cfg_strict = {**top_cfg_loose, "max_rise_to_neck_pct": 0.15}
    assert detect_double_top_hit(top_bars, pattern_cfg=top_cfg_loose) is not None
    assert detect_double_top_hit(top_bars, pattern_cfg=top_cfg_strict) is None


def test_double_bottom_gap_configurable_filter():
    """两谷跨度超过 max_trough_gap_bars 时可配置过滤。"""
    from backend_core.strategies.double_bottom.detector import detect_double_bottom

    # 与 test_dblb_detector._bars_w 同构：gap=55 → 两谷间隔约 55
    bars = []
    for i in range(10):
        px = 12.0 - i * 0.05
        bars.append(
            {
                "date": f"2025-01-{i+1:02d}",
                "high": px + 0.1,
                "low": px - 0.1,
                "close": px,
                "volume": 1e6,
            }
        )
    base1 = 10.0
    bars.append(
        {"date": "2025-01-11", "high": base1 + 0.3, "low": base1, "close": base1 + 0.15, "volume": 1.2e6}
    )
    gap = 55
    for i in range(1, gap // 2 + 1):
        px = base1 + i * 0.08
        bars.append(
            {
                "date": f"2025-01-{11+i:02d}" if 11 + i <= 28 else f"2025-02-{11+i-28:02d}",
                "high": px + 0.15,
                "low": px - 0.15,
                "close": px,
                "volume": 1e6,
            }
        )
    neck = base1 + (gap // 2) * 0.08
    for i in range(1, gap // 2 + 1):
        px = neck - i * 0.08
        bars.append(
            {
                "date": f"2025-03-{i:02d}",
                "high": px + 0.15,
                "low": px - 0.15,
                "close": px,
                "volume": 1e6,
            }
        )
    base2 = base1 * 1.01
    bars.append(
        {"date": "2025-03-28", "high": base2 + 0.3, "low": base2, "close": base2 + 0.1, "volume": 1.1e6}
    )
    for i in range(1, 6):
        px = base2 + i * 0.05
        bars.append(
            {
                "date": f"2025-04-{i:02d}",
                "high": px + 0.1,
                "low": px - 0.1,
                "close": px,
                "volume": 1e6,
            }
        )

    cfg_wide = {
        "lookback_days": 200,
        "swing_left": 1,
        "swing_right": 1,
        "min_trough_gap_bars": 8,
        "max_trough_gap_bars": 80,
        "trough_tol_pct": 0.05,
        "min_rise_to_neck_pct": 0.03,
        "max_rise_to_neck_pct": 0.5,
    }
    cfg_tight = {**cfg_wide, "max_trough_gap_bars": 40}
    wide_hit = detect_double_bottom(bars, pattern_cfg=cfg_wide)
    tight_hit = detect_double_bottom(bars, pattern_cfg=cfg_tight)
    assert wide_hit is not None
    assert wide_hit["trough_gap_bars"] > 40
    assert tight_hit is None

    # 显式高低摆动：构造更明显的头肩底价格路径
    closes = [30, 28, 26, 24, 22, 20]  # 下行
    closes += [19, 18.5, 19.2, 18.8]  # 左肩低
    closes += [21, 22.5, 23, 22]  # 颈点1
    closes += [17, 16, 16.5, 16.2]  # 头更低
    closes += [20, 22, 23.5, 22.8]  # 颈点2
    closes += [18.5, 18.2, 18.8]  # 右肩
    closes += [21, 23, 24.5, 25]  # 突破
    bars = _bars_from_closes(closes)
    piv = extract_pivot_sequence(bars, max_bars=120, fractal=1)
    hits = detect_head_shoulders(bars, piv)
    # 枢轴不足时允许空；有则校验字段
    for h in hits:
        assert h["pattern_family"] == "head_shoulders"
        assert h["pattern_type"] in ("head_shoulders_top", "head_shoulders_bottom")
        reason = h.get("reason") or ""
        for p in h.get("pivots") or []:
            d = str((p or {}).get("date") or "")[:10]
            if d:
                assert d in reason


def test_detect_all_counted_reports_hidden_invalidated(monkeypatch):
    """过滤前统计 invalidated_count，默认列表不含失效项。"""
    import backend_core.analysis.chart_patterns.engine as engine_mod

    bars = _bars_from_closes([10.0] * 40)
    fake = [
        {
            "pattern_type": "head_shoulders_top",
            "status": "invalidated",
            "confidence": 0.4,
            "key_levels": {},
        },
        {
            "pattern_type": "head_shoulders_bottom",
            "status": "invalidated",
            "confidence": 0.3,
            "key_levels": {},
        },
        {
            "pattern_type": "double_bottom",
            "status": "forming",
            "confidence": 0.5,
            "key_levels": {},
        },
    ]

    monkeypatch.setattr(engine_mod, "detect_double_extremes", lambda *a, **k: [fake[2]])
    monkeypatch.setattr(engine_mod, "detect_head_shoulders", lambda *a, **k: fake[:2])
    monkeypatch.setattr(engine_mod, "detect_triangles", lambda *a, **k: [])
    monkeypatch.setattr(engine_mod, "detect_wedges_flags", lambda *a, **k: [])
    monkeypatch.setattr(engine_mod, "apply_pattern_lifecycle", lambda hits, seq: hits)
    monkeypatch.setattr(engine_mod, "nms_overlapping_patterns", lambda hits, **k: hits)
    monkeypatch.setattr(engine_mod, "extract_pivot_sequence", lambda seq: [])

    visible, inv_n = detect_all_counted(bars, types=None, include_invalidated=False)
    assert inv_n == 2
    assert len(visible) == 1
    assert visible[0]["status"] == "forming"
    assert all(h.get("status") != "invalidated" for h in visible)

    all_hits, inv_n2 = detect_all_counted(bars, types=None, include_invalidated=True)
    assert inv_n2 == 2
    assert len(all_hits) == 3


def test_detect_all_empty_short_bars():
    bars = _bars_from_closes([10, 11, 12])
    assert detect_all(bars) == []
    assert detect_all_counted(bars) == ([], 0)

def test_triangle_and_wedge_smoke():
    # 收敛通道：高点下移 + 低点上移
    closes = []
    for i in range(40):
        mid = 20
        amp = 3 - i * 0.05
        closes.append(mid + (amp if i % 2 == 0 else -amp))
    bars = _bars_from_closes(closes)
    # 仅验证不抛异常
    detect_triangles(bars)
    detect_wedges(bars)


def test_wedge_endpoints_direction_ok():
    hi_ok = [{"price": 6.68}, {"price": 6.29}, {"price": 6.10}]
    lo_ok = [{"price": 5.80}, {"price": 5.60}, {"price": 5.40}]
    assert wedge_endpoints_direction_ok(hi_ok, lo_ok, falling=True) is True

    # 铜陵有色类误报：末高 7.00 > 首高 6.68
    hi_bad = [{"price": 6.68}, {"price": 6.29}, {"price": 7.00}]
    lo_bad = [{"price": 5.80}, {"price": 5.60}, {"price": 5.40}]
    assert wedge_endpoints_direction_ok(hi_bad, lo_bad, falling=True) is False

    # 容差内不算破坏
    hi_eps = [{"price": 10.0}, {"price": 9.5}, {"price": 10.0 * (1 + WEDGE_ENDPOINT_REL_EPS * 0.5)}]
    lo_eps = [{"price": 8.0}, {"price": 7.8}, {"price": 7.6}]
    assert wedge_endpoints_direction_ok(hi_eps, lo_eps, falling=True) is True

    hi_up = [{"price": 10.0}, {"price": 10.5}, {"price": 11.0}]
    lo_up = [{"price": 8.0}, {"price": 8.4}, {"price": 8.8}]
    assert wedge_endpoints_direction_ok(hi_up, lo_up, falling=False) is True
    assert wedge_endpoints_direction_ok(hi_up, lo_up, falling=True) is False


def test_detect_wedges_rejects_last_high_above_first():
    """末高明显高于首高时不得报下降楔形；拟合枢轴与展示一致为 3 个。"""
    bars = _bars_from_closes([6.0 + (i % 3) * 0.1 for i in range(40)])
    pivots = [
        {"kind": "high", "price": 6.68, "index": 10, "date": "2024-07-06"},
        {"kind": "low", "price": 5.80, "index": 12, "date": "2024-07-08"},
        {"kind": "high", "price": 6.29, "index": 14, "date": "2024-07-10"},
        {"kind": "low", "price": 5.60, "index": 16, "date": "2024-07-12"},
        {"kind": "high", "price": 7.00, "index": 30, "date": "2024-08-10"},
        {"kind": "low", "price": 5.40, "index": 32, "date": "2024-08-12"},
    ]
    assert detect_wedges(bars, pivots) == []


def test_detect_wedges_accepts_declining_endpoints():
    bars = _bars_from_closes([6.0] * 40)
    # 高点/低点整体下行且通道收敛，回归同向为负
    pivots = [
        {"kind": "high", "price": 12.0, "index": 5, "date": "2024-01-05"},
        {"kind": "low", "price": 9.0, "index": 8, "date": "2024-01-08"},
        {"kind": "high", "price": 11.0, "index": 15, "date": "2024-01-15"},
        {"kind": "low", "price": 8.5, "index": 18, "date": "2024-01-18"},
        {"kind": "high", "price": 10.0, "index": 25, "date": "2024-01-25"},
        {"kind": "low", "price": 8.2, "index": 28, "date": "2024-01-28"},
    ]
    hits = detect_wedges(bars, pivots)
    assert len(hits) == 1
    assert hits[0]["pattern_type"] == "falling_wedge"
    highs = [p for p in hits[0]["pivots"] if p.get("role") == "high"]
    lows = [p for p in hits[0]["pivots"] if p.get("role") == "low"]
    assert len(highs) == 3 and len(lows) == 3
    assert highs[-1]["price"] <= highs[0]["price"] * (1 + WEDGE_ENDPOINT_REL_EPS)
    kl = hits[0]["key_levels"]
    assert wedge_slopes_converging(
        kl["upper_slope"], kl["lower_slope"], falling=True
    )


def test_detect_wedges_rejects_diverging_slopes():
    """端点下行且宽度略收敛，但 |下沿斜率| > |上沿|（发散）→ 不报下降楔形。"""
    bars = _bars_from_closes([9.0] * 45)
    # 不等距枢轴：端点宽度收敛，但 linreg 下沿更陡（发散）
    pivots = [
        {"kind": "high", "price": 11.5, "index": 5, "date": "2024-01-05"},
        {"kind": "low", "price": 8.0, "index": 8, "date": "2024-01-08"},
        {"kind": "high", "price": 10.5, "index": 10, "date": "2024-01-10"},
        {"kind": "low", "price": 6.5, "index": 20, "date": "2024-01-20"},
        {"kind": "high", "price": 10.0, "index": 30, "date": "2024-01-30"},
        {"kind": "low", "price": 6.8, "index": 28, "date": "2024-01-28"},
    ]
    from backend_core.analysis.chart_patterns.pivots import linreg_slope

    hi = [p for p in pivots if p["kind"] == "high"]
    lo = [p for p in pivots if p["kind"] == "low"]
    hs = linreg_slope([float(p["index"]) for p in hi], [float(p["price"]) for p in hi])
    ls = linreg_slope([float(p["index"]) for p in lo], [float(p["price"]) for p in lo])
    assert hs is not None and ls is not None
    assert hs < 0 and ls < 0
    assert abs(ls) > abs(hs)
    assert wedge_slopes_converging(hs, ls, falling=True) is False
    first_w = abs(hi[0]["price"] - lo[0]["price"])
    last_w = abs(hi[-1]["price"] - lo[-1]["price"])
    assert last_w < first_w * 0.95  # 宽度条件仍满足，仅斜率发散应拒绝
    assert detect_wedges(bars, pivots) == []


def test_wedge_slopes_converging_rising():
    assert wedge_slopes_converging(0.05, 0.12, falling=False) is True
    assert wedge_slopes_converging(0.12, 0.05, falling=False) is False
    assert wedge_slopes_converging(-0.12, -0.05, falling=True) is True
    assert wedge_slopes_converging(-0.05, -0.12, falling=True) is False


def test_scan_limits_constants():
    assert DEFAULT_SCAN_LIMIT <= HARD_SCAN_CAP
    assert HARD_SCAN_CAP == 200


def test_normalize_price_adjust():
    from backend_core.analysis.chart_patterns.scanner import normalize_price_adjust
    import pytest

    assert normalize_price_adjust("qfq") == "qfq"
    assert normalize_price_adjust("QFQ") == "qfq"
    assert normalize_price_adjust(None) == "none"
    assert normalize_price_adjust("") == "none"
    with pytest.raises(ValueError):
        normalize_price_adjust("hfq")


def test_apply_qfq_to_code_bars_smoke():
    """前复权路径 smoke：因子现算后 OHLC 变化。"""
    from datetime import date
    from unittest.mock import MagicMock, patch

    import pytest

    from backend_core.analysis.chart_patterns.scanner import apply_qfq_to_code_bars

    bars = [
        {"date": "2024-01-02", "open": 10, "high": 11, "low": 9, "close": 10, "volume": 1},
        {"date": "2024-01-03", "open": 20, "high": 21, "low": 19, "close": 20, "volume": 1},
    ]
    ensured = {
        "factors": [(date(2024, 1, 2), 1.0), (date(2024, 1, 3), 2.0)],
        "factor_fetched": False,
        "source": "akshare_sina_qfq",
        "adj_factor_asof": "2024-01-03",
        "factor_source": "auto",
    }
    with patch(
        "backend_api.utils.adj_quotes.ensure_adj_factors", return_value=ensured
    ):
        qfq, meta = apply_qfq_to_code_bars(MagicMock(), "600519", bars)
    assert qfq[0]["close"] == pytest.approx(5.0)
    assert qfq[1]["close"] == pytest.approx(20.0)
    assert meta["source"] == "akshare_sina_qfq"


def test_patterns_route_adjust_qfq_passthrough():
    """GET /api/analysis/patterns/{code}?adjust=qfq 透传到检测前的 OHLC。"""
    import sys
    from datetime import date
    from pathlib import Path
    from unittest.mock import MagicMock, patch

    import pytest
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root))
    sys.path.insert(0, str(root / "backend_api"))

    # 先加载模块，避免 patch 时 backend_api.stock 尚未挂载子模块
    import backend_api.permissions as perm_mod  # noqa: F401
    import backend_api.stock.stock_analysis_routes as levels_routes
    import backend_core.analysis.chart_patterns.engine as engine_mod
    import backend_core.strategies.double_bottom.data_loader as dl
    from backend_api.database import get_db
    from backend_api.stock.pattern_routes import router

    app = FastAPI()
    app.include_router(router)

    def _fake_db():
        yield MagicMock()

    app.dependency_overrides[get_db] = _fake_db
    client = TestClient(app)

    bars = [
        {"date": "2024-01-02", "open": 10, "high": 11, "low": 9, "close": 10, "volume": 1},
        {"date": "2024-01-03", "open": 20, "high": 21, "low": 19, "close": 20, "volume": 1},
    ]
    # 补足长度以通过 len(bars)>=30 分支（detect 已 mock）
    for i in range(28):
        bars.append(
            {
                "date": f"2024-02-{i + 1:02d}",
                "open": 20,
                "high": 21,
                "low": 19,
                "close": 20,
                "volume": 1,
            }
        )
    ensured = {
        "factors": [(date(2024, 1, 2), 1.0), (date(2024, 1, 3), 2.0)],
        "factor_fetched": True,
        "source": "akshare_sina_qfq",
        "adj_factor_asof": "2024-01-03",
        "factor_source": "auto",
    }
    fake_hit = {
        "pattern_type": "double_bottom",
        "status": "forming",
        "confidence": 0.5,
        "key_levels": {"last_close": 5.0},
    }

    with patch.object(perm_mod, "user_has_permission", return_value=True), patch.object(
        levels_routes,
        "resolve_levels_stock_identifier",
        return_value={"status": "ok", "code": "600519", "name": "贵州茅台"},
    ), patch.object(dl, "batch_load_ohlc_asc", return_value={"600519": bars}), patch.object(
        dl, "load_names", return_value={"600519": "贵州茅台"}
    ), patch.object(
        dl, "resolve_effective_trade_date", return_value="2024-01-03"
    ), patch(
        "backend_api.utils.adj_quotes.ensure_adj_factors", return_value=ensured
    ), patch.object(
        engine_mod, "detect_all_counted", return_value=([fake_hit], 0)
    ) as det:
        resp = client.get(
            "/api/analysis/patterns/600519?adjust=qfq&types=double_extremes"
        )

    assert resp.status_code == 200
    body = resp.json()
    assert body["success"] is True
    assert body["price_adjust"] == "qfq"
    assert body.get("adj_meta", {}).get("factor_fetched") is True
    assert body.get("invalidated_count") == 0
    call_bars = det.call_args.args[0]
    assert call_bars[0]["close"] == pytest.approx(5.0)


def test_patterns_route_reports_invalidated_count():
    """默认不返回失效项时，响应仍带 invalidated_count。"""
    import sys
    from pathlib import Path
    from unittest.mock import MagicMock, patch

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root))
    sys.path.insert(0, str(root / "backend_api"))

    import backend_api.permissions as perm_mod  # noqa: F401
    import backend_api.stock.stock_analysis_routes as levels_routes
    import backend_core.analysis.chart_patterns.engine as engine_mod
    import backend_core.strategies.double_bottom.data_loader as dl
    from backend_api.database import get_db
    from backend_api.stock.pattern_routes import router

    app = FastAPI()
    app.include_router(router)

    def _fake_db():
        yield MagicMock()

    app.dependency_overrides[get_db] = _fake_db
    client = TestClient(app)

    bars = [
        {
            "date": f"2024-01-{i + 1:02d}",
            "open": 10,
            "high": 11,
            "low": 9,
            "close": 10,
            "volume": 1,
        }
        for i in range(31)
    ]

    with patch.object(perm_mod, "user_has_permission", return_value=True), patch.object(
        levels_routes,
        "resolve_levels_stock_identifier",
        return_value={"status": "ok", "code": "000630", "name": "铜陵有色"},
    ), patch.object(dl, "batch_load_ohlc_asc", return_value={"000630": bars}), patch.object(
        dl, "load_names", return_value={"000630": "铜陵有色"}
    ), patch.object(
        dl, "resolve_effective_trade_date", return_value="2026-08-12"
    ), patch.object(
        engine_mod, "detect_all_counted", return_value=([], 2)
    ):
        resp = client.get(
            "/api/analysis/patterns/000630?adjust=none&types=head_shoulders&asof=2026-08-12"
        )

    assert resp.status_code == 200
    body = resp.json()
    assert body["success"] is True
    assert body["hit_count"] == 0
    assert body["items"] == []
    assert body["invalidated_count"] == 2


def test_hs_bottom_rejects_shallow_head_like_double_bottom():
    """头仅略低于左肩（~1%）→ 不报头肩底（002979 类近似双底）。"""
    bars = _bars_from_closes([55.0] * 50)
    for b in bars:
        b["high"] = float(b["close"]) + 0.5
        b["low"] = float(b["close"]) - 0.5
    pivots = [
        {"kind": "low", "price": 49.67, "index": 5, "date": bars[5]["date"]},
        {"kind": "high", "price": 56.02, "index": 10, "date": bars[10]["date"]},
        {"kind": "low", "price": 49.12, "index": 15, "date": bars[15]["date"]},  # 深约 1.1%
        {"kind": "high", "price": 56.50, "index": 20, "date": bars[20]["date"]},  # 对称颈线避免先撞不对称
        {"kind": "low", "price": 51.18, "index": 25, "date": bars[25]["date"]},
    ]
    hits = detect_head_shoulders(bars, pivots)
    assert hits == []


def test_hs_bottom_rejects_extreme_neck_asymmetry():
    """颈线两峰相对差过大（56 vs 76）→ 不报，即使头深度足够。"""
    bars = _bars_from_closes([55.0] * 50)
    for b in bars:
        b["high"] = float(b["close"]) + 0.5
        b["low"] = float(b["close"]) - 0.5
    pivots = [
        {"kind": "low", "price": 52.0, "index": 5, "date": bars[5]["date"]},
        {"kind": "high", "price": 56.02, "index": 10, "date": bars[10]["date"]},
        {"kind": "low", "price": 48.0, "index": 15, "date": bars[15]["date"]},  # 相对肩深 >3%
        {"kind": "high", "price": 76.20, "index": 20, "date": bars[20]["date"]},
        {"kind": "low", "price": 51.0, "index": 25, "date": bars[25]["date"]},
    ]
    mid = (56.02 + 76.20) / 2.0
    assert abs(76.20 - 56.02) / mid > 0.22
    hits = detect_head_shoulders(bars, pivots)
    assert hits == []


def test_hs_bottom_slanted_neck_in_key_levels():
    """合格头肩底：斜颈字段齐全；近乎水平颈线时仍可破位确认。"""
    head = 10.0
    ls_px, rs_px = 12.0, 12.1
    n1_px, n2_px = 14.0, 14.2
    neck = (n1_px + n2_px) / 2.0
    n = 50
    bars = _bars_from_closes([13.0] * n)
    for b in bars:
        b["high"] = float(b["close"]) + 0.05
        b["low"] = float(b["close"]) - 0.05
    rs_i = 25
    for i in range(30, n):
        bars[i]["close"] = neck + 0.5
        bars[i]["high"] = neck + 0.8
        bars[i]["low"] = neck + 0.2
    pivots = [
        {"kind": "low", "price": ls_px, "index": 5, "date": bars[5]["date"]},
        {"kind": "high", "price": n1_px, "index": 10, "date": bars[10]["date"]},
        {"kind": "low", "price": head, "index": 15, "date": bars[15]["date"]},
        {"kind": "high", "price": n2_px, "index": 20, "date": bars[20]["date"]},
        {"kind": "low", "price": rs_px, "index": rs_i, "date": bars[rs_i]["date"]},
    ]
    hits = detect_head_shoulders(bars, pivots)
    assert len(hits) == 1
    h = hits[0]
    assert h["status"] == "confirmed"
    lv = h["key_levels"]
    assert lv.get("neckline_method") == "slanted"
    assert lv.get("neck_left") == 14.0
    assert lv.get("neck_right") == 14.2
    assert "斜颈" in (h.get("reason") or "")


def test_hs_top_steep_neck_extrapolation_invalidated():
    """陡降斜颈外推穿零/过分偏低 → invalidated，展示颈不为负（000533 类）。"""
    head = 16.78
    ls_px, rs_px = 16.20, 15.35
    n1_px, n2_px = 14.74, 12.51  # 8 根内陡降
    n = 100
    bars = _bars_from_closes([14.0] * n)
    for b in bars:
        b["high"] = float(b["close"]) + 0.05
        b["low"] = float(b["close"]) - 0.05
    # 右肩后价格维持在 12+，永不破「仍为正」的早期斜颈，直至外推崩塌
    for i in range(30, n):
        bars[i]["close"] = 12.5
        bars[i]["high"] = 12.8
        bars[i]["low"] = 12.2
    n1_i, n2_i, rs_i = 10, 18, 25
    pivots = [
        {"kind": "high", "price": ls_px, "index": 5, "date": bars[5]["date"]},
        {"kind": "low", "price": n1_px, "index": n1_i, "date": bars[n1_i]["date"]},
        {"kind": "high", "price": head, "index": 15, "date": bars[15]["date"]},
        {"kind": "low", "price": n2_px, "index": n2_i, "date": bars[n2_i]["date"]},
        {"kind": "high", "price": rs_px, "index": rs_i, "date": bars[rs_i]["date"]},
    ]
    hits = detect_head_shoulders(bars, pivots)
    assert len(hits) == 1
    h = hits[0]
    assert h["pattern_type"] == "head_shoulders_top"
    assert h["status"] == "invalidated"
    neck = float(h["key_levels"]["neckline"])
    assert neck > 0
    assert "斜颈外推失真" in (h.get("reason") or "")
    assert h["key_levels"].get("neckline_method") == "slanted_ref"


def test_hs_bottom_steep_neck_extrapolation_too_low_invalidated():
    """头肩底斜颈外推相对两颈点过低 → invalidated，展示颈>0（002286 类）。"""
    head = 1.20
    ls_px, rs_px = 1.50, 1.55
    n1_px, n2_px = 2.20, 1.80  # 下降斜颈
    n = 95
    bars = _bars_from_closes([1.60] * n)
    for b in bars:
        b["high"] = float(b["close"]) + 0.02
        b["low"] = float(b["close"]) - 0.02
    # 右肩靠后：末日斜颈已外推崩塌，避免途中先破颈确认
    n1_i, n2_i, rs_i = 10, 18, 90
    for i in range(rs_i, n):
        bars[i]["close"] = 1.55
        bars[i]["high"] = 1.58
        bars[i]["low"] = 1.52
    pivots = [
        {"kind": "low", "price": ls_px, "index": 5, "date": bars[5]["date"]},
        {"kind": "high", "price": n1_px, "index": n1_i, "date": bars[n1_i]["date"]},
        {"kind": "low", "price": head, "index": 15, "date": bars[15]["date"]},
        {"kind": "high", "price": n2_px, "index": n2_i, "date": bars[n2_i]["date"]},
        {"kind": "low", "price": rs_px, "index": rs_i, "date": bars[rs_i]["date"]},
    ]
    hits = detect_head_shoulders(bars, pivots)
    assert len(hits) == 1
    h = hits[0]
    assert h["pattern_type"] == "head_shoulders_bottom"
    assert h["status"] == "invalidated"
    neck = float(h["key_levels"]["neckline"])
    assert neck > 0
    assert "斜颈外推失真" in (h.get("reason") or "")
    assert h["key_levels"].get("neckline_method") == "slanted_ref"


def test_double_top_bottom_same_window_mix_downgrade():
    """同窗活跃双顶+双底 → confidence cap、箱体震荡 box、tactical bias_label。"""
    from backend_core.analysis.chart_patterns.engine import annotate_double_extremes_mix
    from backend_core.analysis.pattern_tactical import (
        _has_bias_mix,
        build_pattern_tactical,
    )

    top = make_hit(
        pattern_family="double_extremes",
        pattern_type="double_top",
        status="confirmed",
        confidence=0.72,
        reason="双顶",
        key_levels={"neckline": 10.0, "h1": 12.0, "h2": 11.8, "last_close": 10.2},
        pivots=[
            {"role": "h1", "date": "2026-01-10", "price": 12.0},
            {"role": "h2", "date": "2026-02-20", "price": 11.8},
        ],
        extra={"formed_at": "2026-02-25"},
    )
    bottom = make_hit(
        pattern_family="double_extremes",
        pattern_type="double_bottom",
        status="confirmed",
        confidence=0.70,
        reason="双底",
        key_levels={"neckline": 11.0, "l1": 9.0, "l2": 9.1, "last_close": 10.2},
        pivots=[
            {"role": "l1", "date": "2026-01-15", "price": 9.0},
            {"role": "l2", "date": "2026-02-18", "price": 9.1},
        ],
        extra={"formed_at": "2026-02-28"},
    )
    out = annotate_double_extremes_mix([top, bottom])
    assert all(float(h["confidence"]) <= 0.45 for h in out)
    assert all("交织" in (h.get("reason") or "") for h in out)
    assert all(
        (h.get("key_levels") or {}).get("bias_mix") is True
        or h.get("bias_mix") is True
        for h in out
    )
    for h in out:
        lv = h.get("key_levels") or {}
        assert lv.get("box_low") == 10.0
        assert lv.get("box_high") == 11.0
        assert lv.get("range_label") == "箱体震荡"
        assert h.get("range_box") is True
        assert "箱体震荡" in (h.get("reason") or "")
    primary = out[0]
    assert _has_bias_mix(primary, out) is True
    # 现价夹在双顶颈与双底颈之间：无单边破位，交织 → 震荡 / 箱体震荡
    tac = build_pattern_tactical(out, confluence=None, vp=None)
    assert tac.get("short_bias") == "震荡"
    assert tac.get("bias_label") == "箱体震荡"
    assert "箱体震荡" in (tac.get("rationale") or "")
    assert any(
        e.get("code") == "bias_mix" and e.get("ok") for e in (tac.get("evidence") or [])
    )
    hints = tac.get("buy_hints") or []
    assert hints
    ez = hints[0].get("entry_zone") or {}
    inv = hints[0].get("invalidation")
    assert ez.get("low") is not None and inv is not None
    assert float(inv) < float(ez["low"])
    assert hints[0].get("target") == 11.0


def test_double_top_bottom_shared_pivot_note():
    """双底颈≈双顶 H1 → reason 注同枢轴复用。"""
    from backend_core.analysis.chart_patterns.engine import annotate_double_extremes_mix

    top = make_hit(
        pattern_family="double_extremes",
        pattern_type="double_top",
        status="confirmed",
        confidence=0.7,
        reason="双顶",
        key_levels={"neckline": 9.5, "h1": 11.0, "h2": 10.95, "last_close": 10.2},
        pivots=[
            {"role": "h1", "date": "2026-01-10", "price": 11.0},
            {"role": "h2", "date": "2026-02-20", "price": 10.95},
        ],
        extra={"formed_at": "2026-02-25"},
    )
    bottom = make_hit(
        pattern_family="double_extremes",
        pattern_type="double_bottom",
        status="confirmed",
        confidence=0.68,
        reason="双底",
        key_levels={"neckline": 11.0, "l1": 8.5, "l2": 8.6, "last_close": 10.2},
        pivots=[
            {"role": "l1", "date": "2026-01-15", "price": 8.5},
            {"role": "l2", "date": "2026-02-18", "price": 8.6},
        ],
        extra={"formed_at": "2026-02-28"},
    )
    out = annotate_double_extremes_mix([top, bottom])
    assert all("同枢轴复用" in (h.get("reason") or "") for h in out)


def test_hs_top_invalidated_when_close_breaks_head():
    """头肩顶：右肩后收盘 > 头×1.01 → invalidated。"""
    head = 20.0
    closes = [15.0] * 40 + [head * 1.02]
    bars = _bars_from_closes(closes)
    pivots = [
        {"kind": "high", "price": 18.0, "index": 5, "date": bars[5]["date"]},
        {"kind": "low", "price": 16.0, "index": 10, "date": bars[10]["date"]},
        {"kind": "high", "price": head, "index": 15, "date": bars[15]["date"]},
        {"kind": "low", "price": 15.8, "index": 20, "date": bars[20]["date"]},
        {"kind": "high", "price": 17.8, "index": 25, "date": bars[25]["date"]},
    ]
    hits = detect_head_shoulders(bars, pivots)
    assert len(hits) == 1
    assert hits[0]["pattern_type"] == "head_shoulders_top"
    assert hits[0]["status"] == "invalidated"


def test_hs_top_invalidated_after_rs_spike_even_if_below_neck():
    """头肩顶几何成立 + 右肩后冲高破头，再跌回颈线下 → 必须 invalidated，不得 confirmed。"""
    head = 50.72
    ls_px, rs_px = 48.0, 47.8
    n1_px, n2_px = 40.0, 40.2
    neck = (n1_px + n2_px) / 2.0
    thr = head * INVALIDATE_TOP_MULT
    assert thr > head

    n = 45
    bars = _bars_from_closes([45.0] * n)
    # 压低 high，避免 _bars_from_closes 的 high=c*1.01 误触发
    for b in bars:
        b["high"] = float(b["close"]) + 0.05
        b["low"] = float(b["close"]) - 0.05

    rs_i = 25
    spike_i = 30
    # 右肩后冲高破头（high 与 close 均可；此处用 high）
    bars[spike_i]["high"] = thr + 0.5
    bars[spike_i]["close"] = head * 0.99  # 当日收盘未站上阈值亦可失效
    # 末段跌破颈线：旧规则会 confirmed
    for i in range(35, n):
        bars[i]["close"] = neck - 1.0
        bars[i]["high"] = neck - 0.5
        bars[i]["low"] = neck - 1.5

    assert bars[-1]["close"] < neck
    assert bars[spike_i]["high"] > thr

    pivots = [
        {"kind": "high", "price": ls_px, "index": 5, "date": bars[5]["date"]},
        {"kind": "low", "price": n1_px, "index": 10, "date": bars[10]["date"]},
        {"kind": "high", "price": head, "index": 15, "date": bars[15]["date"]},
        {"kind": "low", "price": n2_px, "index": 20, "date": bars[20]["date"]},
        {"kind": "high", "price": rs_px, "index": rs_i, "date": bars[rs_i]["date"]},
    ]
    hits = detect_head_shoulders(bars, pivots)
    assert len(hits) == 1
    assert hits[0]["pattern_type"] == "head_shoulders_top"
    assert hits[0]["status"] == "invalidated"
    assert hits[0]["status"] != "confirmed"
    # detect_all 默认不返回 invalidated；detect_all_counted 的计数与全量一致
    shown = detect_all(bars, types=["hs"], include_invalidated=False)
    assert all(h.get("status") != "invalidated" for h in shown)
    shown2, inv_n = detect_all_counted(bars, types=["hs"], include_invalidated=False)
    assert shown2 == shown
    raw = detect_all(bars, types=["hs"], include_invalidated=True)
    assert inv_n == sum(1 for h in raw if h.get("status") == "invalidated")
    assert inv_n == len(raw) - len(shown2)


def test_hs_bottom_invalidated_after_rs_dip_even_if_above_neck():
    """头肩底：右肩后下探破头×0.99，再回到颈线上 → 失效，不得 confirmed。"""
    head = 10.0
    ls_px, rs_px = 12.0, 12.1
    n1_px, n2_px = 14.0, 14.2
    neck = (n1_px + n2_px) / 2.0
    thr = head * INVALIDATE_BOTTOM_MULT

    n = 45
    bars = _bars_from_closes([13.0] * n)
    for b in bars:
        b["high"] = float(b["close"]) + 0.05
        b["low"] = float(b["close"]) - 0.05

    rs_i = 25
    dip_i = 30
    bars[dip_i]["low"] = thr - 0.2
    bars[dip_i]["close"] = head * 1.01
    for i in range(35, n):
        bars[i]["close"] = neck + 1.0
        bars[i]["high"] = neck + 1.5
        bars[i]["low"] = neck + 0.5

    assert bars[-1]["close"] > neck
    assert bars[dip_i]["low"] < thr

    pivots = [
        {"kind": "low", "price": ls_px, "index": 5, "date": bars[5]["date"]},
        {"kind": "high", "price": n1_px, "index": 10, "date": bars[10]["date"]},
        {"kind": "low", "price": head, "index": 15, "date": bars[15]["date"]},
        {"kind": "high", "price": n2_px, "index": 20, "date": bars[20]["date"]},
        {"kind": "low", "price": rs_px, "index": rs_i, "date": bars[rs_i]["date"]},
    ]
    hits = detect_head_shoulders(bars, pivots)
    assert len(hits) == 1
    assert hits[0]["pattern_type"] == "head_shoulders_bottom"
    assert hits[0]["status"] == "invalidated"


def test_hs_top_stays_confirmed_after_rebound_above_neck():
    """头肩顶：历史上收盘破颈后，即使末日报收回到颈线上方，仍须 confirmed（不得回 forming）。"""
    head = 20.0
    ls_px, rs_px = 18.0, 17.8
    n1_px, n2_px = 16.0, 15.8
    neck = (n1_px + n2_px) / 2.0

    n = 50
    bars = _bars_from_closes([17.0] * n)
    for b in bars:
        b["high"] = float(b["close"]) + 0.05
        b["low"] = float(b["close"]) - 0.05

    rs_i = 25
    # 破颈
    for i in range(30, 40):
        bars[i]["close"] = neck - 0.5
        bars[i]["high"] = neck - 0.2
        bars[i]["low"] = neck - 0.8
    # 反弹回颈线上方（旧逻辑会改回 forming）
    for i in range(40, n):
        bars[i]["close"] = neck + 0.4
        bars[i]["high"] = neck + 0.6
        bars[i]["low"] = neck + 0.1

    assert bars[35]["close"] < neck
    assert bars[-1]["close"] > neck

    pivots = [
        {"kind": "high", "price": ls_px, "index": 5, "date": bars[5]["date"]},
        {"kind": "low", "price": n1_px, "index": 10, "date": bars[10]["date"]},
        {"kind": "high", "price": head, "index": 15, "date": bars[15]["date"]},
        {"kind": "low", "price": n2_px, "index": 20, "date": bars[20]["date"]},
        {"kind": "high", "price": rs_px, "index": rs_i, "date": bars[rs_i]["date"]},
    ]
    hits = detect_head_shoulders(bars, pivots)
    assert len(hits) == 1
    assert hits[0]["pattern_type"] == "head_shoulders_top"
    assert hits[0]["status"] == "confirmed"
    assert hits[0]["status"] != "forming"
    assert hits[0].get("confirm_date")


def test_hs_bottom_stays_confirmed_after_pullback_below_neck():
    """头肩底：历史上收盘破颈后，即使末日报收回落到颈线下方，仍须 confirmed。"""
    head = 10.0
    ls_px, rs_px = 12.0, 12.1
    n1_px, n2_px = 14.0, 14.2
    neck = (n1_px + n2_px) / 2.0

    n = 50
    bars = _bars_from_closes([13.0] * n)
    for b in bars:
        b["high"] = float(b["close"]) + 0.05
        b["low"] = float(b["close"]) - 0.05

    rs_i = 25
    for i in range(30, 40):
        bars[i]["close"] = neck + 0.5
        bars[i]["high"] = neck + 0.8
        bars[i]["low"] = neck + 0.2
    for i in range(40, n):
        bars[i]["close"] = neck - 0.4
        bars[i]["high"] = neck - 0.1
        bars[i]["low"] = neck - 0.6

    assert bars[35]["close"] > neck
    assert bars[-1]["close"] < neck

    pivots = [
        {"kind": "low", "price": ls_px, "index": 5, "date": bars[5]["date"]},
        {"kind": "high", "price": n1_px, "index": 10, "date": bars[10]["date"]},
        {"kind": "low", "price": head, "index": 15, "date": bars[15]["date"]},
        {"kind": "high", "price": n2_px, "index": 20, "date": bars[20]["date"]},
        {"kind": "low", "price": rs_px, "index": rs_i, "date": bars[rs_i]["date"]},
    ]
    hits = detect_head_shoulders(bars, pivots)
    assert len(hits) == 1
    assert hits[0]["pattern_type"] == "head_shoulders_bottom"
    assert hits[0]["status"] == "confirmed"
    assert hits[0]["status"] != "forming"


def test_nms_falling_wedge_bear_flag_keeps_one():
    """下降楔与下降旗上下沿近同（≤1%）只保留更优者（优先已确认），并注明同源。"""
    d0 = "2024-03-01"
    d1 = "2024-03-20"
    wedge = make_hit(
        pattern_family="wedge_flag",
        pattern_type="falling_wedge",
        status="confirmed",
        confidence=0.62,
        reason="下降楔形",
        key_levels={"upper": 20.0, "lower": 18.0, "last_close": 20.2},
        pivots=[
            {"role": "high", "date": d0, "price": 20.0},
            {"role": "low", "date": d1, "price": 18.0},
        ],
    )
    flag = make_hit(
        pattern_family="wedge_flag",
        pattern_type="bear_flag",
        status="forming",
        confidence=0.42,
        reason="下降旗形",
        key_levels={"upper": 20.1, "lower": 17.95, "last_close": 19.5},
        pivots=[
            {"role": "high", "date": d0, "price": 20.1},
            {"role": "low", "date": d1, "price": 17.95},
        ],
    )
    out = nms_wedge_flag_overlaps([wedge, flag])
    assert len(out) == 1
    assert out[0]["pattern_type"] == "falling_wedge"
    assert out[0]["status"] == "confirmed"
    assert "同源亦曾匹配下降旗形" in out[0]["reason"]
    assert out[0]["nms_suppressed"][0]["pattern_type"] == "bear_flag"


def test_nms_falling_wedge_bull_flag_mutex():
    """下降楔与上升旗同界互斥，优先保留楔形。"""
    d0 = "2024-03-01"
    d1 = "2024-03-20"
    wedge = make_hit(
        pattern_family="wedge_flag",
        pattern_type="falling_wedge",
        status="forming",
        confidence=0.45,
        reason="下降楔形",
        key_levels={"upper": 146.21, "lower": 116.94, "last_close": 140.0},
        pivots=[
            {"role": "high", "date": d0, "price": 146.21},
            {"role": "low", "date": d1, "price": 116.94},
        ],
    )
    flag = make_hit(
        pattern_family="wedge_flag",
        pattern_type="bull_flag",
        status="forming",
        confidence=0.42,
        reason="上升旗形",
        key_levels={"upper": 146.21, "lower": 116.94, "last_close": 140.0},
        pivots=[
            {"role": "high", "date": d0, "price": 146.21},
            {"role": "low", "date": d1, "price": 116.94},
        ],
        extra={"simplified": True},
    )
    out = nms_overlapping_patterns([wedge, flag])
    assert len(out) == 1
    assert out[0]["pattern_type"] == "falling_wedge"
    assert "同源亦曾匹配上升旗形" in out[0]["reason"]



def test_nms_descending_triangle_falling_wedge_keeps_by_flat_lower():
    """下沿近似走平时主分类为下降三角，并在 reason 注明曾匹配下降楔形。"""
    highs = [
        {"role": "high", "date": "2026-05-01", "price": 12.55},
        {"role": "high", "date": "2026-06-10", "price": 11.30},
        {"role": "high", "date": "2026-07-20", "price": 12.14},
    ]
    lows = [
        {"role": "low", "date": "2026-05-15", "price": 10.49},
        {"role": "low", "date": "2026-06-25", "price": 10.45},
        {"role": "low", "date": "2026-08-05", "price": 11.44},
    ]
    slopes = {
        "upper_slope": -0.02,
        "lower_slope": 0.00001,  # 近似走平 → 三角
        "upper": 12.14,
        "lower": 11.44,
        "last_close": 11.80,
    }
    tri = make_hit(
        pattern_family="triangle",
        pattern_type="descending_triangle",
        status="forming",
        confidence=0.56,
        reason="下降三角",
        key_levels=dict(slopes),
        pivots=[*highs, *lows],
    )
    wedge = make_hit(
        pattern_family="wedge_flag",
        pattern_type="falling_wedge",
        status="forming",
        confidence=0.45,
        reason="下降楔形",
        key_levels=dict(slopes),
        pivots=[*highs, *lows],
    )
    out = nms_overlapping_patterns([tri, wedge])
    assert len(out) == 1
    assert out[0]["pattern_type"] == "descending_triangle"
    assert "同源亦曾匹配下降楔形" in out[0]["reason"]


def test_nms_descending_pair_prefers_wedge_when_both_slopes_down():
    """双沿明确下行时主分类为下降楔形（即使三角置信度更高）。"""
    highs = [
        {"role": "high", "date": "2026-05-01", "price": 12.55},
        {"role": "high", "date": "2026-06-10", "price": 11.80},
        {"role": "high", "date": "2026-07-20", "price": 11.20},
    ]
    lows = [
        {"role": "low", "date": "2026-05-15", "price": 11.00},
        {"role": "low", "date": "2026-06-25", "price": 10.60},
        {"role": "low", "date": "2026-08-05", "price": 10.20},
    ]
    slopes = {
        "upper_slope": -0.03,
        "lower_slope": -0.02,  # 双沿下行 → 楔形
        "upper": 11.20,
        "lower": 10.20,
        "last_close": 10.50,
    }
    tri = make_hit(
        pattern_family="triangle",
        pattern_type="descending_triangle",
        status="forming",
        confidence=0.56,
        reason="下降三角",
        key_levels=dict(slopes),
        pivots=[*highs, *lows],
    )
    wedge = make_hit(
        pattern_family="wedge_flag",
        pattern_type="falling_wedge",
        status="forming",
        confidence=0.45,
        reason="下降楔形",
        key_levels=dict(slopes),
        pivots=[*highs, *lows],
    )
    out = nms_overlapping_patterns([tri, wedge])
    assert len(out) == 1
    assert out[0]["pattern_type"] == "falling_wedge"
    assert "同源亦曾匹配下降三角" in out[0]["reason"]


def test_nms_triangle_wedge_by_pivot_homology_without_bound_match():
    """上下沿略有差异但仍同源枢轴时，亦应 NMS；下沿走平则留三角。"""
    highs = [
        {"role": "high", "date": "2026-05-01", "price": 12.55},
        {"role": "high", "date": "2026-06-10", "price": 11.30},
        {"role": "high", "date": "2026-07-20", "price": 12.14},
    ]
    lows = [
        {"role": "low", "date": "2026-05-15", "price": 10.49},
        {"role": "low", "date": "2026-06-25", "price": 10.45},
        {"role": "low", "date": "2026-08-05", "price": 11.44},
    ]
    tri = make_hit(
        pattern_family="triangle",
        pattern_type="descending_triangle",
        status="forming",
        confidence=0.56,
        reason="下降三角",
        key_levels={
            "upper": 12.14,
            "lower": 10.45,
            "last_close": 11.80,
            "upper_slope": -0.02,
            "lower_slope": 0.00001,
        },
        pivots=[*highs, *lows],
    )
    wedge = make_hit(
        pattern_family="wedge_flag",
        pattern_type="falling_wedge",
        status="forming",
        confidence=0.45,
        reason="下降楔形",
        # 故意让上下沿差 > 1%，仅靠枢轴同源触发
        key_levels={
            "upper": 13.50,
            "lower": 9.80,
            "last_close": 11.80,
            "upper_slope": -0.02,
            "lower_slope": 0.00001,
        },
        pivots=[*highs, *lows],
    )
    out = nms_overlapping_patterns([wedge, tri])
    assert len(out) == 1
    assert out[0]["pattern_type"] == "descending_triangle"
    assert "同源亦曾匹配下降楔形" in out[0]["reason"]


def test_breakout_threshold_documented():
    assert BREAKOUT_UP_MULT == 1.005
    assert BREAKOUT_DOWN_MULT == 0.995
    assert breakout_up(20.2, 20.0) is True
    assert breakout_up(20.05, 20.0) is False
    # ATR 5.2% 时缓冲约 1.56%：高出 1% 仍不算确认，高出 2% 才算
    atr = 20.0 * 0.052
    assert breakout_up(20.2, 20.0, atr=atr) is False
    assert breakout_up(20.4, 20.0, atr=atr) is True
    assert breakout_down(19.8, 20.0, atr=atr) is False
    assert breakout_down(19.6, 20.0, atr=atr) is True
    st, _ = consolidation_status(20.2, 20.0, 18.0, expect_up=True, atr=atr)
    assert st == "forming"
    assert "K线" in SLOPE_UNIT_NOTE or "交易日" in SLOPE_UNIT_NOTE


def test_expert_analysis_no_wait_breakout_when_confirmed_wedge():
    """已确认下降楔形时，专家解读不得写「宜等待边界有效突破」。"""
    import json
    import subprocess
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    script = root / "test" / "_pattern_expert_node_check.mjs"
    items = [
        {
            "pattern_type": "falling_wedge",
            "status": "confirmed",
            "confidence": 0.62,
            "key_levels": {"upper": 20.0, "lower": 18.0, "last_close": 20.2},
            "pivots": [{"role": "high", "date": "2024-03-01", "price": 20.0}],
            "formed_at": "2024-03-01",
        },
        {
            "pattern_type": "symmetrical_triangle",
            "status": "forming",
            "confidence": 0.45,
            "key_levels": {"upper": 21.0, "lower": 17.0, "last_close": 20.2},
            "pivots": [],
            "formed_at": "2024-03-05",
        },
    ]
    proc = subprocess.run(
        ["node", str(script), json.dumps(items, ensure_ascii=False)],
        cwd=str(root),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if proc.returncode != 0 and (
        "not found" in (proc.stderr or "").lower()
        or "不是内部或外部命令" in (proc.stderr or "")
        or proc.returncode == 127
    ):
        import pytest

        pytest.skip(f"node unavailable: {proc.stderr}")
    assert proc.returncode == 0, proc.stderr or proc.stdout
    out = json.loads(proc.stdout.strip().splitlines()[-1])
    short = out.get("shortTerm") or ""
    assert "宜等待边界有效突破" not in short
    assert "已确认" in short and ("下降楔" in short or "上破" in short)
    conflict_items = items[:1] + [
        {
            "pattern_type": "head_shoulders_top",
            "status": "confirmed",
            "confidence": 0.7,
            "key_levels": {"neckline": 19.0, "head": 22.0, "last_close": 18.5},
            "pivots": [],
            "formed_at": "2024-03-10",
        }
    ]
    proc2 = subprocess.run(
        ["node", str(script), json.dumps(conflict_items, ensure_ascii=False)],
        cwd=str(root),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert proc2.returncode == 0, proc2.stderr or proc2.stdout
    out2 = json.loads(proc2.stdout.strip().splitlines()[-1])
    assert "冲突" in (out2.get("mediumTerm") or "")


def test_expert_key_levels_upper_role_after_up_breakout():
    """已确认上破后，关键位置中上沿文案应为「突破后转支撑」而非「突破参考」。"""
    import json
    import subprocess
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    script = root / "test" / "_pattern_expert_node_check.mjs"
    items = [
        {
            "pattern_type": "falling_wedge",
            "status": "confirmed",
            "confidence": 0.70,
            "key_levels": {"upper": 38.88, "lower": 35.0, "last_close": 40.5},
            "pivots": [{"role": "high", "date": "2026-07-01", "price": 38.88}],
            "formed_at": "2026-08-01",
        }
    ]
    proc = subprocess.run(
        ["node", str(script), json.dumps(items, ensure_ascii=False)],
        cwd=str(root),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if proc.returncode != 0 and (
        "not found" in (proc.stderr or "").lower()
        or "不是内部或外部命令" in (proc.stderr or "")
        or proc.returncode == 127
    ):
        import pytest

        pytest.skip(f"node unavailable: {proc.stderr}")
    assert proc.returncode == 0, proc.stderr or proc.stdout
    out = json.loads(proc.stdout.strip().splitlines()[-1])
    ref = out.get("keyLevelsRef") or ""
    assert "38.88" in ref or "38.9" in ref
    assert "突破后转支撑" in ref
    assert "上沿（突破参考）" not in ref


def test_expert_vacuum_skips_stale_forming_hs_top():
    """仅过期 forming 头肩顶时，主形态应为「暂无主导形态」，并可附归档背景/共振带。"""
    import json
    import subprocess
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    script = root / "test" / "_pattern_expert_node_check.mjs"
    items = [
        {
            "pattern_type": "head_shoulders_top",
            "status": "forming",
            "confidence": 0.55,
            "key_levels": {"neckline": 13.91, "head": 16.0, "last_close": 14.5},
            "pivots": [{"role": "RS", "date": "2026-03-01", "price": 15.0}],
            "formed_at": "2026-03-01",
        },
        {
            "pattern_type": "head_shoulders_bottom",
            "status": "archived",
            "confidence": 0.7,
            "key_levels": {"neckline": 12.0, "head": 10.0, "last_close": 14.5},
            "pivots": [],
            "formed_at": "2026-05-01",
            "reason": "头肩底；生命周期已结束（测幅目标已兑现≥15.00，已归档）",
        },
    ]
    opts = {
        "asof": "2026-08-12",
        "confluenceZones": {
            "supports": [
                {
                    "center": 14.2,
                    "low": 14.0,
                    "high": 14.4,
                    "strength": 8.5,
                    "sources": ["pivot", "ma"],
                }
            ],
            "resistances": [],
            "nearest_support_zone": {
                "center": 14.2,
                "low": 14.0,
                "high": 14.4,
                "strength": 8.5,
            },
        },
    }
    proc = subprocess.run(
        [
            "node",
            str(script),
            json.dumps(items, ensure_ascii=False),
            json.dumps(opts, ensure_ascii=False),
        ],
        cwd=str(root),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if proc.returncode != 0 and (
        "not found" in (proc.stderr or "").lower()
        or "不是内部或外部命令" in (proc.stderr or "")
        or proc.returncode == 127
    ):
        import pytest

        pytest.skip(f"node unavailable: {proc.stderr}")
    assert proc.returncode == 0, proc.stderr or proc.stdout
    out = json.loads(proc.stdout.strip().splitlines()[-1])
    assert out.get("primaryLabel") == "暂无主导形态"
    assert "头肩顶" not in (out.get("primaryLabel") or "")
    assert "暂无主导形态" in (out.get("shortTerm") or "")
    assert "已归档" in (out.get("shortTerm") or "") or "测幅" in (out.get("mediumTerm") or "")
    assert "共振带" in (out.get("shortTerm") or "") or "共振带" in (out.get("mediumTerm") or "")
    struct = (out.get("structureText") or "") + (out.get("structureHtml") or "")
    assert "14.20" in struct or "14.2" in struct
    assert "多维共振带" in struct
    assert "等待形态边界突破" not in struct
    assert "结构整理期" in (out.get("shortTerm") or "") or "结构整理期" in (
        out.get("mediumTerm") or ""
    )


def _synthetic_cup_with_handle_closes(*, breakout: bool = True):
    """构造前期上涨 + 左沿→杯底→右沿→浅柄（可选上破）收盘序列。"""
    closes = []
    for i in range(35):
        closes.append(65.0 + i * 1.0)
    closes.extend([100.0] * 10)
    for i in range(1, 21):
        closes.append(100.0 - 25.0 * ((i / 20.0) ** 0.85))
    closes.extend([75.0, 74.9, 75.1, 75.0])
    for i in range(1, 21):
        closes.append(75.0 + 24.5 * ((i / 20.0) ** 0.9))
    closes.append(100.0)
    for i in range(1, 9):
        closes.append(100.0 - 7.0 * (i / 8.0))
    closes.extend([93.2, 94.0, 95.5, 96.5])
    if breakout:
        closes.extend([101.5, 102.0, 103.0])
    else:
        closes.extend([97.0, 97.5, 98.0])
    return closes


def _cup_test_pattern_cfg():
    from backend_core.strategies.cup_bottom.config import get_default_cupb_config, merge_pattern_cfg

    cfg = merge_pattern_cfg(get_default_cupb_config())
    cfg["cup_u_shape_required"] = False
    cfg["volume"] = {"enabled": False}
    cfg["handle_retrace_of_rim_min"] = 0.05
    return cfg


def test_cup_with_handle_confirmed_breakout():
    from backend_core.analysis.chart_patterns.cup_handle import detect_cup_with_handle

    bars = _bars_from_closes(_synthetic_cup_with_handle_closes(breakout=True))
    hits = detect_cup_with_handle(bars, pattern_cfg=_cup_test_pattern_cfg())
    assert len(hits) == 1
    h = hits[0]
    assert h["pattern_family"] == "cup_handle"
    assert h["pattern_type"] == "cup_with_handle"
    assert h["status"] == "confirmed"
    assert h["key_levels"]["rim"] >= h["key_levels"]["handle_low"]


def test_cup_with_handle_forming_in_handle():
    from backend_core.analysis.chart_patterns.cup_handle import detect_cup_with_handle

    bars = _bars_from_closes(_synthetic_cup_with_handle_closes(breakout=False))
    hits = detect_cup_with_handle(bars, pattern_cfg=_cup_test_pattern_cfg())
    assert len(hits) == 1
    assert hits[0]["status"] == "forming"


def test_detect_all_includes_cup_handle_family():
    bars = _bars_from_closes(_synthetic_cup_with_handle_closes(breakout=True))
    hits = detect_all(bars, types=["cup_handle"], pattern_cfg=_cup_test_pattern_cfg())
    types = {h["pattern_type"] for h in hits}
    assert "cup_with_handle" in types


def test_cup_with_handle_ref_bars_sync_prices():
    from backend_core.analysis.chart_patterns.cup_handle import detect_cup_with_handle

    closes = _synthetic_cup_with_handle_closes(breakout=True)
    qfq_bars = _bars_from_closes(closes)
    raw_closes = [round(c * 1.05, 4) for c in closes]
    raw_bars = _bars_from_closes(raw_closes)
    hits = detect_cup_with_handle(qfq_bars, ref_bars=raw_bars, pattern_cfg=_cup_test_pattern_cfg())
    assert len(hits) == 1
    h = hits[0]
    assert h.get("cup_price_basis") == "unadjusted_ref"
    left_date = h["pivots"][0]["date"]
    raw_row = next(
        b for b in raw_bars if str(b["date"])[:10] == left_date
    )
    raw_left = float(raw_row["high"])
    assert h["key_levels"]["left_rim"] == round(raw_left, 4)


def test_head_shoulders_time_asymmetry_downgrades_confidence():
    from backend_core.analysis.chart_patterns.head_shoulders import _apply_time_symmetry

    bars = [{"date": f"2024-01-{i+1:02d}", "close": 10} for i in range(40)]
    conf, reason, ratio = _apply_time_symmetry(
        0.75,
        "头肩顶",
        bars,
        {"index": 2, "price": 10},
        {"index": 8, "price": 12},
        {"index": 30, "price": 10},
    )
    assert ratio > 1.8
    assert conf == round(0.75 * 0.6, 2)
    assert "时间不对称" in reason

    kept, reason2, ratio2 = _apply_time_symmetry(
        0.7,
        "头肩顶",
        bars,
        {"index": 2},
        {"index": 12},
        {"index": 22},
    )
    assert kept == 0.7
    assert ratio2 <= 1.8
    assert "时间不对称" not in reason2


def _synthetic_range_box_bars_and_pivots(*, breakout_up: bool = False):
    """构造近端平行箱体 10–12；可选末根上破。"""
    closes = []
    for _ in range(8):
        for i in range(5):
            closes.append(10 + i * 0.4)
        for i in range(5):
            closes.append(12 - i * 0.4)
    closes.append(12.3 if breakout_up else 11.0)
    bars = _bars_from_closes(closes)
    for b in bars:
        c = float(b["close"])
        if abs(c - 12) < 0.2:
            b["high"] = max(float(b["high"]), 12.1)
        if abs(c - 10) < 0.2:
            b["low"] = min(float(b["low"]), 9.9)
    if breakout_up:
        bars[-1]["high"] = 12.5
        bars[-1]["close"] = 12.3
    pivots = []
    for j, idx in enumerate([10, 15, 20, 25, 30, 35, 40, 45]):
        if idx >= len(bars):
            break
        if j % 2 == 0:
            pivots.append(
                {
                    "kind": "high",
                    "price": 12.0,
                    "index": idx,
                    "date": bars[idx]["date"],
                }
            )
            bars[idx]["high"] = 12.1
        else:
            pivots.append(
                {
                    "kind": "low",
                    "price": 10.0,
                    "index": idx,
                    "date": bars[idx]["date"],
                }
            )
            bars[idx]["low"] = 9.9
    return bars, pivots


def test_range_box_forming_and_breakout():
    from backend_core.analysis.chart_patterns.range_box import detect_range_box

    bars, pivots = _synthetic_range_box_bars_and_pivots(breakout_up=False)
    hits = detect_range_box(bars, pivots)
    assert len(hits) == 1
    h = hits[0]
    assert h["pattern_family"] == "range_box"
    assert h["pattern_type"] == "range_box"
    assert h["status"] == "forming"
    lv = h["key_levels"]
    assert lv.get("box_high") == 12.0
    assert lv.get("box_low") == 10.0
    assert lv.get("range_label") == "箱体震荡"
    assert h.get("range_box") is True

    bars2, pivots2 = _synthetic_range_box_bars_and_pivots(breakout_up=True)
    hits2 = detect_range_box(bars2, pivots2)
    assert len(hits2) == 1
    assert hits2[0]["status"] == "confirmed"


def test_range_box_in_detect_all_and_tactical():
    from backend_core.analysis.pattern_tactical import build_pattern_tactical

    bars, pivots = _synthetic_range_box_bars_and_pivots(breakout_up=False)
    # 仅测族注册：用 pivots 直检后并入 detect_all 族开关
    from backend_core.analysis.chart_patterns.range_box import detect_range_box

    hits = detect_range_box(bars, pivots)
    assert hits
    assert "range_box" in normalize_families(["range_box", "rectangle"])
    all_hits = detect_all(bars, types=["range_box"])
    # 无定制 pivots 时可能因 ZigZag 未抽出平行枢轴而空；族开关本身可用
    assert isinstance(all_hits, list)

    tac = build_pattern_tactical(hits, confluence=None, vp=None)
    assert tac.get("short_bias") == "震荡"
    assert tac.get("bias_label") == "箱体震荡"
    assert "箱体震荡" in (tac.get("rationale") or "")
    assert any(
        (h.get("pattern_type") == "range_box") for h in hits
    )
