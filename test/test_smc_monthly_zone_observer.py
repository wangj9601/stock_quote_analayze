# -*- coding: utf-8 -*-
"""月度 SMC 观察策略（月线看涨 OB/FVG）单元测试。"""

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend_core.analysis.smc_events.monthly_zone_observer import (
    _is_broken_after_month_end,
    classify_zone_relation,
    zones_overlap,
)
from backend_core.analysis.smc_events.monthly_zone_storage import (
    delete_stale_monthly_zone_observations,
    ensure_monthly_zone_table,
    get_monthly_zone_detail,
    list_available_observe_dates,
    query_monthly_zone_observations,
    upsert_monthly_zone_observations,
)


def _make_sqlite_session():
    engine = create_engine("sqlite:///:memory:")
    Session = sessionmaker(bind=engine)
    return Session()


def test_classify_zone_relation():
    # 进入区间：下沿 10，上沿 12，收盘 11 -> inside, depth=50%
    rel, dist, depth = classify_zone_relation(11.0, 10.0, 12.0, max_near_pct=15.0)
    assert rel == "inside"
    assert dist == 0.0
    assert depth == 50.0

    # 接近区间：收盘 12.6 距上沿 12 为 +5.0%
    rel, dist, depth = classify_zone_relation(12.6, 10.0, 12.0, max_near_pct=15.0)
    assert rel == "near"
    assert dist == 5.0
    assert depth is None

    # 超出阈值：收盘 14.0 距上沿 12 为 +16.67% > 15%
    assert classify_zone_relation(14.0, 10.0, 12.0, max_near_pct=15.0) == (None, None, None)

    # 跌破下沿：收盘 9.9 < 10.0
    assert classify_zone_relation(9.9, 10.0, 12.0, max_near_pct=15.0) == (None, None, None)


def test_zones_overlap_and_broken_check():
    assert zones_overlap(10.0, 12.0, 11.5, 13.0) is True
    assert zones_overlap(10.0, 12.0, 12.1, 13.0) is False

    post_ok = [{"date": "2026-12-05", "close": 10.1}]
    post_broken = [{"date": "2026-12-05", "close": 9.8}]
    assert _is_broken_after_month_end(post_ok, 10.0) is False
    assert _is_broken_after_month_end(post_broken, 10.0) is True


def test_storage_upsert_and_dynamic_threshold_query():
    db = _make_sqlite_session()
    try:
        ensure_monthly_zone_table(db)
        rows = [
            {
                "trade_date": "2026-12-24",
                "closed_month_end": "2026-11-30",
                "code": "000001",
                "name": "平安银行",
                "price_adjust": "qfq",
                "close": 10.5,
                "daily_low": 10.2,
                "daily_high": 10.8,
                "monthly_trend": "uptrend",
                "monthly_trend_label": "上升趋势",
                "has_ob": True,
                "ob_relation": "inside",
                "ob_dist_pct": 0.0,
                "ob_depth_pct": 50.0,
                "ob_low": 10.0,
                "ob_high": 11.0,
                "ob_mid": 10.5,
                "ob_bar_date": "2026-09-30",
                "ob_source_event": "choch_bullish",
                "ob_volume_confirmed": True,
                "ob_height_pct": 9.5,
                "ob_count": 1,
                "has_fvg": True,
                "fvg_relation": "near",
                "fvg_dist_pct": 4.0,
                "fvg_low": 9.8,
                "fvg_high": 10.1,
                "fvg_mid": 9.95,
                "fvg_status": "open",
                "fvg_end_date": "2026-10-30",
                "fvg_count": 1,
                "match_type": "resonance",
                "best_relation": "inside",
                "best_dist_pct": 0.0,
                "zones_overlap": True,
                "detail": {"matched_obs": [{"low": 10.0, "high": 11.0}], "matched_fvgs": []},
            },
            {
                "trade_date": "2026-12-24",
                "closed_month_end": "2026-11-30",
                "code": "000002",
                "name": "万科A",
                "price_adjust": "qfq",
                "close": 8.64,
                "daily_low": 8.5,
                "daily_high": 8.7,
                "monthly_trend": "transition",
                "monthly_trend_label": "趋势转换",
                "has_ob": False,
                "has_fvg": True,
                "fvg_relation": "near",
                "fvg_dist_pct": 8.0,
                "fvg_low": 7.5,
                "fvg_high": 8.0,
                "fvg_mid": 7.75,
                "fvg_status": "partial",
                "fvg_end_date": "2026-08-31",
                "fvg_count": 1,
                "match_type": "fvg",
                "best_relation": "near",
                "best_dist_pct": 8.0,
                "zones_overlap": False,
                "detail": {"matched_obs": [], "matched_fvgs": [{"low": 7.5, "high": 8.0}]},
            },
            {
                "trade_date": "2026-12-24",
                "closed_month_end": "2026-11-30",
                "code": "000003",
                "name": "ST样例",
                "price_adjust": "qfq",
                "close": 5.0,
                "has_ob": True,
                "ob_relation": "inside",
                "ob_dist_pct": 0.0,
                "ob_low": 4.8,
                "ob_high": 5.2,
                "ob_count": 1,
                "has_fvg": False,
                "match_type": "ob",
                "best_relation": "inside",
                "best_dist_pct": 0.0,
                "zones_overlap": False,
                "detail": {},
            },
        ]
        saved = upsert_monthly_zone_observations(db, rows)
        assert saved == 3

        # 阈值 5% + 排除 ST -> 仅命中 000001（共振）
        res5 = query_monthly_zone_observations(db, near_threshold_pct=5.0, exclude_st=True)
        assert res5["total"] == 1
        assert res5["items"][0]["code"] == "000001"
        assert res5["items"][0]["match_type"] == "resonance"
        assert res5["summary"]["resonance"] == 1

        # 阈值 3% -> 000001 的 FVG(4%) 不再命中，降级为仅 OB！
        res3 = query_monthly_zone_observations(db, near_threshold_pct=3.0, exclude_st=True)
        assert res3["total"] == 1
        assert res3["items"][0]["match_type"] == "ob"
        assert res3["items"][0]["has_fvg"] is False
        assert res3["items"][0]["zones_overlap"] is False

        # 阈值 10% + 包含 ST 且关闭垃圾股过滤 -> 3 只全命中
        res10 = query_monthly_zone_observations(
            db, near_threshold_pct=10.0, exclude_st=False, exclude_trash=False
        )
        assert res10["total"] == 3
        assert res10["summary"]["inside"] == 2
        assert res10["summary"]["near"] == 1

        # 详情查询
        rec_id = res5["items"][0]["id"]
        detail = get_monthly_zone_detail(db, rec_id)
        assert detail is not None
        assert len(detail["detail"]["matched_obs"]) == 1

        # 日期列表
        dates = list_available_observe_dates(db)
        assert len(dates) == 1
        assert dates[0]["trade_date"] == "2026-12-24"

        # 清理过期记录
        deleted = delete_stale_monthly_zone_observations(db, "2026-12-24", ["000001"])
        assert deleted == 2
        after = query_monthly_zone_observations(db, near_threshold_pct=15.0, exclude_st=False)
        assert after["total"] == 1
    finally:
        db.close()


def test_exclude_trash_filter_behavior(monkeypatch):
    import backend_core.analysis.trash_stock_filter as tsf

    def _fake_trash_filter(db, items, **kwargs):
        kept = [x for x in items if x["code"] != "000002"]
        blocked = len(items) - len(kept)
        return kept, {"blocked_count": blocked}

    monkeypatch.setattr(tsf, "apply_trash_stock_filter", _fake_trash_filter)

    db = _make_sqlite_session()
    try:
        ensure_monthly_zone_table(db)
        rows = [
            {
                "trade_date": "2026-12-24",
                "closed_month_end": "2026-11-30",
                "code": "000001",
                "name": "优质股",
                "close": 10.5,
                "has_ob": True,
                "ob_relation": "inside",
                "ob_dist_pct": 0.0,
                "ob_low": 10.0,
                "ob_high": 11.0,
                "has_fvg": False,
                "match_type": "ob",
                "best_relation": "inside",
                "best_dist_pct": 0.0,
                "zones_overlap": False,
            },
            {
                "trade_date": "2026-12-24",
                "closed_month_end": "2026-11-30",
                "code": "000002",
                "name": "垃圾股样例",
                "close": 2.0,
                "has_ob": True,
                "ob_relation": "inside",
                "ob_dist_pct": 0.0,
                "ob_low": 1.8,
                "ob_high": 2.2,
                "has_fvg": False,
                "match_type": "ob",
                "best_relation": "inside",
                "best_dist_pct": 0.0,
                "zones_overlap": False,
            },
        ]
        upsert_monthly_zone_observations(db, rows)

        on_res = query_monthly_zone_observations(
            db, near_threshold_pct=5.0, exclude_st=True, exclude_trash=True
        )
        assert on_res["total"] == 1
        assert on_res["items"][0]["code"] == "000001"
        assert on_res["summary"]["trash_blocked_count"] == 1

        off_res = query_monthly_zone_observations(
            db, near_threshold_pct=5.0, exclude_st=True, exclude_trash=False
        )
        assert off_res["total"] == 2
        assert off_res["summary"]["trash_blocked_count"] == 0
    finally:
        db.close()


def test_scheduled_task_skips_holiday(monkeypatch):
    import backend_core.data_collectors.workflow.session_guard as sg
    from backend_core.analysis.smc_events.monthly_zone_observer import (
        scheduled_smc_monthly_zone_observe_cn,
    )

    monkeypatch.delenv("ENABLE_SMC_MONTHLY_OBSERVE", raising=False)
    monkeypatch.setattr(sg, "cn_session_closed_today", lambda: True)
    res = scheduled_smc_monthly_zone_observe_cn()
    assert res == {"skipped": True, "reason": "A股休市/节假日跳过"}
