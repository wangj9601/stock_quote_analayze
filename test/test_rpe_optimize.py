"""RPE 优化方案：基准、配置隔离、质量过滤、结构、回测度量尺、主板块去重。"""

from datetime import datetime, timedelta

from backend_core.strategies.rpe.config import (
    RPEConfigManager,
    get_default_rpe_config,
    get_optimized_rpe_config,
)
from backend_core.strategies.rpe.filters import (
    catch_up_quality_filter,
    structure_filter,
    trend_veto_ex,
)
from backend_core.strategies.rpe.listed_board import resolve_limit_pct
from backend_core.strategies.rpe.sector_benchmark import (
    compute_equal_weight_return_benchmark,
    compute_vwap_benchmark,
)
from backend_core.strategies.rpe.signal_storage import dedupe_rpe_rows_by_code
from backend_core.strategies.rpe.zscore import latest_zscore
from backend_core.strategies.rpe.backtest_runner import _hit_rate, _load_signal_window


def test_default_skeleton_keeps_legacy_behavior():
    cfg = get_default_rpe_config()
    assert cfg["price_adjust"] == "none"
    assert cfg["benchmark_mode"] == "vwap_legacy"
    assert cfg["catch_up_quality"]["enabled"] is False
    assert cfg["min_sector_slope_60"] == 0.0
    assert cfg["veto_on_missing_slope"] is False
    assert cfg["scan"]["board_kind"] == "concept"
    assert cfg["min_upside_pct"] == 0.0
    assert cfg["max_downside_pct"] == 0.0


def test_optimized_config_is_isolated_from_default():
    base = get_default_rpe_config()
    opt = get_optimized_rpe_config()
    assert base["price_adjust"] == "none"
    assert opt["price_adjust"] == "qfq"
    assert opt["benchmark_mode"] == "index_or_ew"
    assert opt["catch_up_quality"]["enabled"] is True
    assert opt["scan"]["board_kind"] == "industry"
    assert opt["scan"]["max_members_by_kind"]["concept"] == 500
    merged = RPEConfigManager()._deep_merge(base, {"z_lead": 2.0})
    assert merged["price_adjust"] == "none"
    assert merged["benchmark_mode"] == "vwap_legacy"


def test_t0_defers_when_first_day_missing():
    closes = {}
    bm = []
    for i in range(50):
        d = f"2024-03-{(i % 28) + 1:02d}" if i < 28 else f"2024-04-{(i - 27):02d}"
        bm.append({"date": d, "i_t": 100.0 + i})
        if i == 0:
            continue  # 首日个股缺数，t0 顺延
        closes[d] = 10.0 + i * 0.01
    info = latest_zscore(closes, bm, 20)
    assert info is not None
    assert info["ratio_base_date"] == bm[1]["date"]


def test_index_ew_not_polluted_by_single_volume_spike():
    panel = {}
    dates = [f"2024-01-{i:02d}" for i in range(1, 12)]
    for k in range(6):
        bars = []
        for i, d in enumerate(dates):
            bars.append({"date": d, "close": 10.0 + k, "volume": 100.0, "amount": 1000.0})
        panel[f"00000{k+1}"] = bars
    ew1 = compute_equal_weight_return_benchmark(panel, min_members=5)
    # 单只低价股末日成交量放大 10 倍，收益链不应被拉动
    panel["000001"][-1]["volume"] = 1000.0
    ew2 = compute_equal_weight_return_benchmark(panel, min_members=5)
    assert ew1 and ew2
    assert abs(ew1[-1]["i_t"] - ew2[-1]["i_t"]) < 1e-9

    dm = {}
    for d in dates:
        dm[d] = [(10.0, 100.0), (2.0, 100.0)]
    v1 = compute_vwap_benchmark(dm)
    dm[dates[-1]] = [(10.0, 100.0), (2.0, 1000.0)]
    v2 = compute_vwap_benchmark(dm)
    assert abs(v1[-1]["i_t"] - v2[-1]["i_t"]) > 0.5


def test_quality_filter_and_relations():
    bars = []
    bm = []
    px = 10.0
    for i in range(70):
        d = (datetime(2024, 1, 1) + timedelta(days=i)).strftime("%Y-%m-%d")
        px = px * 0.992  # 持续阴跌，20 日跌幅会超 12%
        bars.append({"date": d, "close": px, "high": px, "low": px, "volume": 1000})
        bm.append({"date": d, "i_t": 100.0})
    qcfg = get_optimized_rpe_config()["catch_up_quality"]
    out = catch_up_quality_filter(bars, bm, code="000001", name="测试", cfg=qcfg)
    assert out["quality_ok"] is False
    assert "self_return_20d" in out["failed"] or "self_return_5d" in out["failed"]

    # 仅创新低但当日跌幅温和：构造 20 日缓跌但末日 -1%
    bars2 = []
    px = 12.0
    for i in range(70):
        d = (datetime(2024, 1, 1) + timedelta(days=i)).strftime("%Y-%m-%d")
        if i < 69:
            px = px * 0.999
        else:
            px = px * 0.99
        bars2.append({"date": d, "close": px})
        bm_i = 100.0 * (0.999 ** i)
        bm[i]["i_t"] = bm_i
    # 同步下跌使相关足够；主要断言不因“新低”单独失败
    out2 = catch_up_quality_filter(bars2, bm, code="000001", name="测试", cfg=qcfg)
    assert "new_low" not in (out2.get("failed") or [])


def test_quality_or_is_not_used_for_self_return():
    """20 日与 5 日必须同时满足；只破一条也失败。"""
    qcfg = dict(get_optimized_rpe_config()["catch_up_quality"])
    bars = []
    bm = []
    px = 10.0
    for i in range(70):
        d = (datetime(2024, 1, 1) + timedelta(days=i)).strftime("%Y-%m-%d")
        if i >= 65:
            px = px * 0.97  # 近 5 日急跌
        else:
            px = px * 1.001
        bars.append({"date": d, "close": px})
        bm.append({"date": d, "i_t": 100.0 + i * 0.1})
    out = catch_up_quality_filter(bars, bm, code="000001", name="平安银行", cfg=qcfg)
    assert out["quality_ok"] is False
    assert "self_return_5d" in out["failed"]


def test_dual_slope_and_r2():
    old = trend_veto_ex(
        enabled=True,
        slope_60=-0.0001,
        min_sector_slope_60=0.0,
        min_sector_slope_r2=0.0,
        veto_on_missing_slope=False,
    )
    assert old["trend_veto"] is True
    missing_pass = trend_veto_ex(
        enabled=True, slope_60=None, veto_on_missing_slope=False
    )
    assert missing_pass["trend_veto"] is False
    missing_veto = trend_veto_ex(
        enabled=True, slope_60=None, veto_on_missing_slope=True
    )
    assert missing_veto["trend_veto"] is True
    r2_fail = trend_veto_ex(
        enabled=True,
        slope_60=0.001,
        slope_r2=0.05,
        min_sector_slope_60=0.0005,
        min_sector_slope_r2=0.15,
        enable_short_slope_veto=True,
        slope_short=0.001,
        veto_on_missing_slope=True,
    )
    assert r2_fail["trend_veto"] is True
    short_fail = trend_veto_ex(
        enabled=True,
        slope_60=0.001,
        slope_r2=0.4,
        min_sector_slope_60=0.0005,
        min_sector_slope_r2=0.15,
        enable_short_slope_veto=True,
        slope_short=-0.0001,
        veto_on_missing_slope=True,
    )
    assert short_fail["trend_veto"] is True


def test_structure_rr_buffer_and_max_downside():
    # 旧口径：贴近支撑 RR 虚高可通过
    old = structure_filter(10.0, 9.97, 12.0, min_rr=1.5)
    assert old["structure_valid"] is True
    buffered = structure_filter(
        10.0, 9.97, 10.2, min_rr=1.5, min_downside_pct=0.015, min_upside_pct=0.06
    )
    assert buffered["structure_valid"] is False
    far = structure_filter(
        10.0, 8.5, None, min_rr=1.5, max_downside_pct=0.10
    )
    assert far["structure_valid"] is False
    assert far["reason"] == "max_downside"


def test_limit_pct_boards():
    assert resolve_limit_pct("000001") == 0.10
    assert resolve_limit_pct("300001") == 0.20
    assert resolve_limit_pct("688001") == 0.20
    assert resolve_limit_pct("830001") == 0.30
    assert resolve_limit_pct("000001", "ST示例") == 0.05


class _FakeEngine:
    def __init__(self, bars):
        self.loader = self
        self._bars = bars
        self.calls = []

    def load_bars(self, code, *, end_date=None, limit=250, adjust="none", **kwargs):
        self.calls.append({"code": code, "end_date": end_date, "limit": limit})
        rows = list(self._bars)
        if end_date:
            rows = [b for b in rows if b["date"] <= end_date]
        if limit:
            rows = rows[-int(limit) :]
        return rows


def test_backtest_window_uses_signal_date_not_latest():
    bars = []
    start = datetime(2023, 1, 2)
    for i in range(200):
        d = (start + timedelta(days=i)).strftime("%Y-%m-%d")
        bars.append({"date": d, "open": 10, "high": 10.2, "low": 9.8, "close": 10, "volume": 1})
    engine = _FakeEngine(bars)
    signal = bars[20]["date"]
    loaded, err = _load_signal_window(
        engine, "000001", signal, horizon=40, delay=5, price_adjust="none"
    )
    assert err is None
    assert any(b["date"] == signal for b in loaded)
    assert engine.calls[0]["end_date"] is not None
    # 无 end_date 的旧实现会取到最新 120 根，信号日会被丢掉
    latest_only = bars[-120:]
    assert signal not in [b["date"] for b in latest_only]


def test_hit_rate_requires_target_before_break():
    bars = []
    start = datetime(2024, 1, 2)
    for i in range(30):
        d = (start + timedelta(days=i)).strftime("%Y-%m-%d")
        high = 10.0
        close = 10.0
        if i == 12:
            close = 8.0  # 先破位
        if i == 15:
            high = 12.0  # 后达标
        bars.append({"date": d, "open": 10, "high": high, "low": 8, "close": close, "volume": 1})
    engine = _FakeEngine(bars)
    samples = [
        {
            "code": "000001",
            "date": bars[10]["date"],
            "close": 10.0,
            "nearest_support": 9.0,
        }
    ]
    summary = _hit_rate(engine, samples, 10, 0.08, delay=5, price_adjust="none")
    assert summary["total_samples"] == 1
    assert summary["hit_count"] == 0


def test_industry_dedupe_prefers_fewest_members():
    rows = [
        {
            "code": "002371",
            "z_score": -2.0,
            "signal_type": "catch_up",
            "entry_signal": True,
            "sector_id": "SEMI",
            "detail": {"sector_member_count": 186, "rpe_rank_score": 0.9},
        },
        {
            "code": "002371",
            "z_score": -1.8,
            "signal_type": "catch_up",
            "entry_signal": True,
            "sector_id": "SEMIEQ",
            "detail": {"sector_member_count": 24, "rpe_rank_score": 0.4},
        },
    ]
    out = dedupe_rpe_rows_by_code(rows, board_kind="industry", dedupe_rule="rank")
    assert len(out) == 1
    assert out[0]["sector_id"] == "SEMIEQ"


def test_primary_board_fewest_sql_orders_ascending():
    from unittest.mock import MagicMock

    from backend_core.strategies.rpe.data_loader import RPEDataLoader

    mock_db = MagicMock()
    mock_db.execute.return_value.fetchone.return_value = ("884229", "半导体设备", 24)
    loader = RPEDataLoader(db_session=mock_db, board_code_source="tonghuashun")
    out = loader._pick_primary_board_among("002371", "industry", pick="fewest", min_members=5)
    assert out["board_code"] == "884229"
    sql_text = str(mock_db.execute.call_args[0][0])
    assert "cnt.n ASC" in sql_text


def test_qfq_drop_note_warns_over_five_percent():
    from backend_core.strategies.rpe.scheduled_precompute import _qfq_factor_drop_note

    assert "WARN>5%" not in _qfq_factor_drop_note(5, 100)
    note = _qfq_factor_drop_note(6, 100)
    assert "WARN>5%" in note
    assert "6/100" in note


def test_apply_qfq_records_missing_factor_drop():
    from unittest.mock import MagicMock, patch

    from backend_core.strategies.rpe.data_loader import RPEDataLoader

    loader = RPEDataLoader(db_session=MagicMock())
    bars = [{"date": "2026-12-17", "open": 1, "high": 1, "low": 1, "close": 1, "volume": 1}]

    class _Err(Exception):
        pass

    with patch(
        "backend_api.utils.adj_quotes.ensure_adj_factors",
        side_effect=Exception("missing factor"),
    ):
        out = loader._apply_qfq_bars(MagicMock(), "000001", bars)
    assert out == []
    assert "000001" in loader.qfq_dropped_codes()
