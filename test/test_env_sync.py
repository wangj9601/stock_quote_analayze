"""环境同步：Key 鉴权、策略 name upsert、观察股缺用户跳过。"""
from datetime import datetime
from unittest.mock import MagicMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend_api.auth import get_current_admin
from backend_api.database import get_db
from backend_api.env_sync.auth import hash_sync_key, verify_sync_key
from backend_api.env_sync.config_store import (
    add_server_key,
    delete_server_key,
    get_server_config_public,
)
from backend_api.env_sync.gateway_routes import router as gateway_router
from backend_api.env_sync.admin_routes import router as admin_router
from backend_api.env_sync.services.strategy_configs import (
    export_strategy_configs,
    import_strategy_configs,
)
from backend_api.env_sync.services.trade_observe import import_trade_observe
from backend_api.models import (
    Base,
    EnvSyncServerConfig,
    EnvSyncServerKey,
    GMSStrategyConfig,
    UrtTradeObserveStock,
    User,
)


SQLALCHEMY_DATABASE_URL = "sqlite:///:memory:"
engine = create_engine(
    SQLALCHEMY_DATABASE_URL,
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


@pytest.fixture
def db():
    Base.metadata.create_all(bind=engine)
    session = TestingSessionLocal()
    try:
        yield session
    finally:
        session.close()
        Base.metadata.drop_all(bind=engine)


def test_expand_modules_granular():
    from backend_api.env_sync import (
        DEFAULT_RESOURCES,
        ALL_RESOURCES,
        expand_modules,
        needs_date_range,
    )

    assert expand_modules(None) == list(DEFAULT_RESOURCES)
    assert "historical_quotes" not in expand_modules(None)
    assert expand_modules(["urt_strategy_configs"]) == ["urt_strategy_configs"]
    assert expand_modules(["gms_trade"]) == [
        "gms_trade_observe_stocks",
        "gms_trade_observe_history",
        "gms_formal_trades",
    ]
    assert "gms_strategy_configs" in expand_modules(["strategy_configs"])
    assert expand_modules(["basic_info"]) == [
        "stock_basic_info",
        "stock_basic_info_hk",
        "hk_index_basic_info",
    ]
    assert expand_modules(["quotes"]) == ["historical_quotes", "historical_quotes_hk"]
    assert expand_modules(["fund_flow"]) == [
        "stock_fund_flow_daily",
        "stock_fund_flow_daily_hk",
        "stock_fund_flow_em_daily",
        "stock_margin_daily",
    ]
    assert expand_modules(["fund_info"]) == [
        "stock_fund_flow_daily",
        "stock_fund_flow_daily_hk",
        "stock_fund_flow_em_daily",
        "stock_margin_daily",
    ]
    assert expand_modules(["stock_fund_flow_daily"]) == ["stock_fund_flow_daily"]
    assert expand_modules(["stock_margin_daily"]) == ["stock_margin_daily"]
    assert "rs_ratings" in expand_modules(["computed_results"])
    assert "gms_signal_trace" in expand_modules(["computed_results"])
    assert "sepa_signal_trace" in expand_modules(["computed_results"])
    assert "cupb_signal_trace" in expand_modules(["computed_results"])
    assert "smc_structure_events" in expand_modules(["computed_results"])
    assert "smc_structure_events" in expand_modules(["computed_info"])
    assert expand_modules(["smc_structure_events"]) == ["smc_structure_events"]
    assert "cupb_strategy_configs" in expand_modules(["strategy_configs"])
    assert "stock_recommend_brief" in expand_modules(["computed_info"])
    assert "stock_structure_idea" in expand_modules(["computed_info"])
    assert expand_modules(["stock_structure_idea"]) == ["stock_structure_idea"]
    assert expand_modules(["rs_ratings"]) == ["rs_ratings"]
    assert expand_modules(["adj_factors"]) == ["stock_adj_factor"]
    assert expand_modules(["stock_adj_factor"]) == ["stock_adj_factor"]
    assert expand_modules(["fina_indicator"]) == ["stock_fina_indicator"]
    assert expand_modules(["stock_fina_indicator"]) == ["stock_fina_indicator"]
    assert expand_modules(["fina_info"]) == ["stock_fina_indicator"]
    assert expand_modules(["permissions"]) == [
        "frontend_permissions",
        "frontend_roles",
        "role_permissions",
    ]
    assert expand_modules(["permissions_resources"]) == [
        "frontend_permissions",
        "frontend_roles",
        "role_permissions",
    ]
    assert expand_modules(["user_accounts"]) == [
        "users",
        "user_permissions",
        "watchlist_groups",
        "watchlist",
    ]
    assert expand_modules(["user_info"]) == expand_modules(["user_accounts"])
    assert expand_modules(["watchlist"]) == ["watchlist"]
    assert expand_modules(["stock_basic"]) == [
        "stock_basic_info",
        "stock_basic_info_hk",
        "hk_index_basic_info",
    ]
    assert "frontend_permissions" not in expand_modules(None)
    assert "users" not in expand_modules(None)
    assert "watchlist" not in expand_modules(None)
    assert "user_permissions" not in expand_modules(None)
    assert needs_date_range(["historical_quotes"]) is True
    assert needs_date_range(["stock_fund_flow_daily"]) is True
    assert needs_date_range(["stock_fund_flow_daily_hk"]) is True
    assert needs_date_range(["stock_fund_flow_em_daily"]) is True
    assert needs_date_range(["stock_margin_daily"]) is True
    assert needs_date_range(["rs_ratings"]) is True
    assert needs_date_range(["board_fund_flow_daily"]) is True
    assert needs_date_range(["smc_structure_events"]) is True
    assert needs_date_range(["stock_adj_factor"]) is False
    assert needs_date_range(["stock_fina_indicator"]) is False
    assert needs_date_range(["stock_basic_info"]) is False
    assert set(ALL_RESOURCES) >= set(DEFAULT_RESOURCES)
    assert "frontend_permissions" in ALL_RESOURCES
    assert "users" in ALL_RESOURCES
    assert "user_permissions" in ALL_RESOURCES
    assert "watchlist" in ALL_RESOURCES
    assert "watchlist_groups" in ALL_RESOURCES
    assert "stock_adj_factor" in ALL_RESOURCES
    assert "stock_fina_indicator" in ALL_RESOURCES
    assert "stock_fund_flow_daily" in ALL_RESOURCES
    assert "stock_fund_flow_daily_hk" in ALL_RESOURCES
    assert "stock_fund_flow_em_daily" in ALL_RESOURCES
    assert "stock_margin_daily" in ALL_RESOURCES
    assert "rs_ratings" in ALL_RESOURCES
    assert "market_daily_review" in ALL_RESOURCES
    assert "smc_structure_events" in ALL_RESOURCES
    assert "stock_adj_factor" not in expand_modules(None)
    assert "stock_fina_indicator" not in expand_modules(None)
    assert "stock_fund_flow_daily" not in expand_modules(None)
    assert "stock_margin_daily" not in expand_modules(None)
    assert "rs_ratings" not in expand_modules(None)
    assert "smc_structure_events" not in expand_modules(None)
    try:
        expand_modules(["no_such"])
        assert False
    except ValueError:
        pass


def test_filter_modules_for_bundle():
    from backend_api.env_sync import filter_modules_for_bundle

    mods = [
        "gms_strategy_configs",
        "frontend_permissions",
        "frontend_roles",
        "stock_basic_info",
    ]
    assert filter_modules_for_bundle("permissions_resources", mods) == [
        "frontend_permissions",
        "frontend_roles",
    ]
    assert filter_modules_for_bundle("strategy_configs", mods) == [
        "gms_strategy_configs",
    ]
    assert filter_modules_for_bundle("stock_basic", mods) == ["stock_basic_info"]
    assert filter_modules_for_bundle("adj_factors", ["stock_adj_factor", "historical_quotes"]) == [
        "stock_adj_factor"
    ]
    assert filter_modules_for_bundle(
        "fina_indicator", ["stock_fina_indicator", "stock_adj_factor"]
    ) == ["stock_fina_indicator"]
    assert filter_modules_for_bundle("unknown_bundle", mods) == []
    assert filter_modules_for_bundle(
        "user_accounts",
        ["users", "watchlist", "frontend_permissions", "gms_strategy_configs"],
    ) == ["users", "watchlist"]


def test_fina_indicator_export_import(db):
    from datetime import datetime
    from backend_api.env_sync.services import export_modules, import_modules
    from backend_api.models import StockFinaIndicator

    db.add(
        StockFinaIndicator(
            code="000001",
            end_date="20241231",
            ann_date="20250430",
            eps=1.2,
            basic_eps_yoy=25.0,
            roe=15.0,
            update_time=datetime(2025, 5, 1, 10, 0, 0),
        )
    )
    db.add(
        StockFinaIndicator(
            code="000001",
            end_date="20231231",
            ann_date="20240420",
            eps=1.0,
            basic_eps_yoy=10.0,
            update_time=datetime(2024, 4, 21, 10, 0, 0),
        )
    )
    db.commit()

    # 不传日期=全库导出
    payload = export_modules(db, ["stock_fina_indicator"])
    assert "fina_indicator" in payload["bundles"]
    rows = payload["bundles"]["fina_indicator"]["items"]["stock_fina_indicator"]
    assert len(rows) == 2

    # 传日期区间=按 ann_date 或 update_time 增量过滤（而非报告期 end_date）
    ranged = export_modules(
        db,
        ["stock_fina_indicator"],
        start_date="2025-04-01",
        end_date="2025-05-05",
    )
    ranged_rows = ranged["bundles"]["fina_indicator"]["items"]["stock_fina_indicator"]
    assert len(ranged_rows) == 1
    assert ranged_rows[0]["end_date"] == "20241231"
    assert ranged["bundles"]["fina_indicator"]["date_range"]["filter"] == "ann_date_or_update_time"

    db.query(StockFinaIndicator).delete()
    db.commit()
    assert db.query(StockFinaIndicator).count() == 0

    import_modules(db, payload["bundles"], modules=["stock_fina_indicator"])
    assert db.query(StockFinaIndicator).count() == 2
    row = (
        db.query(StockFinaIndicator)
        .filter(
            StockFinaIndicator.code == "000001",
            StockFinaIndicator.end_date == "20241231",
        )
        .first()
    )
    assert row is not None
    assert row.eps == 1.2
    assert row.basic_eps_yoy == 25.0

def test_quotes_require_date_range(db):
    from backend_api.env_sync.services import export_modules
    from backend_api.env_sync.services.market_data import (
        import_quotes,
        validate_date_range,
    )
    from backend_api.models import HistoricalQuotes
    from datetime import date

    try:
        validate_date_range(None, None, require=True)
        assert False
    except ValueError:
        pass

    try:
        export_modules(db, ["historical_quotes"])
        assert False
    except ValueError as e:
        assert "start_date" in str(e)

    db.add(
        HistoricalQuotes(
            code="000001",
            name="平安银行",
            date=date(2024, 1, 2),
            open=10.0,
            close=10.5,
            high=10.6,
            low=9.9,
            volume=1000,
        )
    )
    db.add(
        HistoricalQuotes(
            code="000001",
            name="平安银行",
            date=date(2024, 1, 10),
            open=11.0,
            close=11.2,
            high=11.3,
            low=10.8,
            volume=2000,
        )
    )
    db.commit()

    out = export_modules(
        db,
        ["historical_quotes"],
        start_date="2024-01-01",
        end_date="2024-01-05",
    )
    rows = out["bundles"]["quotes"]["items"]["historical_quotes"]
    assert len(rows) == 1
    assert rows[0]["date"] == "2024-01-02"

    # 清空后按包导入
    db.query(HistoricalQuotes).delete()
    db.commit()
    result = import_quotes(db, out["bundles"]["quotes"])
    assert result["created"] == 1
    assert db.query(HistoricalQuotes).count() == 1


def test_fund_flow_require_date_range(db):
    from backend_api.env_sync.services import export_modules
    from backend_api.env_sync.services.market_data import import_fund_flow
    from backend_api.models import StockFundFlowDaily, StockFundFlowDailyHK

    try:
        export_modules(db, ["stock_fund_flow_daily"])
        assert False
    except ValueError as e:
        assert "start_date" in str(e)

    db.add(
        StockFundFlowDaily(
            code="000001",
            trade_date="2024-01-02",
            name="平安银行",
            inflow_amount=1e8,
            outflow_amount=9e7,
            net_amount=1e7,
            turnover_amount=5e8,
            source="ths",
        )
    )
    db.add(
        StockFundFlowDaily(
            code="000001",
            trade_date="2024-01-10",
            name="平安银行",
            inflow_amount=2e8,
            outflow_amount=1e8,
            net_amount=1e8,
            turnover_amount=6e8,
            source="ths",
        )
    )
    db.add(
        StockFundFlowDailyHK(
            code="00700",
            trade_date="2024-01-02",
            name="腾讯控股",
            inflow_amount=3e8,
            outflow_amount=2e8,
            net_amount=1e8,
            turnover_amount=9e8,
            outer_volume=1000,
            inner_volume=800,
            source="file",
        )
    )
    db.commit()

    out = export_modules(
        db,
        ["fund_flow"],
        start_date="2024-01-01",
        end_date="2024-01-05",
    )
    cn_rows = out["bundles"]["fund_flow"]["items"]["stock_fund_flow_daily"]
    hk_rows = out["bundles"]["fund_flow"]["items"]["stock_fund_flow_daily_hk"]
    assert len(cn_rows) == 1
    assert cn_rows[0]["trade_date"] == "2024-01-02"
    assert len(hk_rows) == 1
    assert hk_rows[0]["code"] == "00700"

    db.query(StockFundFlowDaily).delete()
    db.query(StockFundFlowDailyHK).delete()
    db.commit()
    result = import_fund_flow(db, out["bundles"]["fund_flow"])
    assert result["created"] == 2
    assert db.query(StockFundFlowDaily).count() == 1
    assert db.query(StockFundFlowDailyHK).count() == 1


def test_iter_fund_flow_push_chunks():
    from backend_api.env_sync.services.market_data import iter_fund_flow_push_chunks

    cn_rows = [
        {"code": f"{i:06d}", "trade_date": "2024-01-02", "net_amount": float(i)}
        for i in range(10)
    ]
    hk_rows = [
        {"code": f"{i:05d}", "trade_date": "2024-01-02", "net_amount": float(i)}
        for i in range(5)
    ]
    margin_rows = [
        {"code": f"{i:06d}", "trade_date": "2024-01-02", "rzye": float(i)}
        for i in range(3)
    ]
    bundle = {
        "module": "fund_flow",
        "items": {
            "stock_fund_flow_daily": cn_rows,
            "stock_fund_flow_daily_hk": hk_rows,
            "stock_margin_daily": margin_rows,
        },
    }
    parts = iter_fund_flow_push_chunks(bundle, chunk_rows=4)
    assert len(parts) == 6  # CN: 4+4+2, HK: 4+1, margin: 3
    assert sum(len((p["items"].get("stock_fund_flow_daily") or [])) for p in parts) == 10
    assert sum(len((p["items"].get("stock_fund_flow_daily_hk") or [])) for p in parts) == 5
    assert sum(len((p["items"].get("stock_margin_daily") or [])) for p in parts) == 3


def test_margin_daily_roundtrip(db):
    from backend_api.env_sync.services import export_modules
    from backend_api.env_sync.services.market_data import import_fund_flow
    from backend_api.models import StockMarginDaily

    try:
        export_modules(db, ["stock_margin_daily"])
        assert False
    except ValueError as e:
        assert "start_date" in str(e)

    db.add(
        StockMarginDaily(
            code="600519",
            trade_date="2024-01-02",
            name="贵州茅台",
            rzye=1.2e9,
            rzmre=3.5e7,
            rzche=2.1e7,
            rqye=5e6,
            rqyl=1000.0,
            rqmcl=200.0,
            rqchl=150.0,
            rzrqye=1.205e9,
            source="tushare",
        )
    )
    db.add(
        StockMarginDaily(
            code="600519",
            trade_date="2024-01-10",
            name="贵州茅台",
            rzye=1.1e9,
            source="tushare",
        )
    )
    db.commit()

    out = export_modules(
        db,
        ["stock_margin_daily"],
        start_date="2024-01-01",
        end_date="2024-01-05",
    )
    rows = out["bundles"]["fund_flow"]["items"]["stock_margin_daily"]
    assert len(rows) == 1
    assert rows[0]["code"] == "600519"
    assert rows[0]["trade_date"] == "2024-01-02"
    assert rows[0]["rzye"] == 1.2e9

    db.query(StockMarginDaily).delete()
    db.commit()
    result = import_fund_flow(db, out["bundles"]["fund_flow"], tables={"stock_margin_daily"})
    assert result["created"] == 1
    saved = db.query(StockMarginDaily).filter_by(code="600519", trade_date="2024-01-02").one()
    assert saved.rzye == 1.2e9
    assert saved.name == "贵州茅台"


def _ensure_smc_structure_events_table(db):
    from sqlalchemy import text

    db.execute(
        text(
            """
            CREATE TABLE IF NOT EXISTS smc_structure_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                code VARCHAR(20) NOT NULL,
                name VARCHAR(200),
                market_type VARCHAR(10) NOT NULL DEFAULT 'CN',
                period VARCHAR(16) NOT NULL DEFAULT 'daily',
                trade_date TEXT NOT NULL,
                event_type VARCHAR(16) NOT NULL,
                direction VARCHAR(16) NOT NULL,
                event_key VARCHAR(40) NOT NULL,
                event_key_label VARCHAR(64),
                level DOUBLE PRECISION,
                level_date TEXT,
                close DOUBLE PRECISION,
                excess_pct DOUBLE PRECISION,
                buffer_mult DOUBLE PRECISION,
                atr DOUBLE PRECISION,
                trend VARCHAR(24),
                trend_label VARCHAR(32),
                structure_bias VARCHAR(16),
                structure_bias_label VARCHAR(16),
                price_adjust VARCHAR(10) NOT NULL DEFAULT 'qfq',
                active_ob_count INTEGER NOT NULL DEFAULT 0,
                open_fvg_count INTEGER NOT NULL DEFAULT 0,
                nearest_ob_direction VARCHAR(16),
                nearest_ob_low DOUBLE PRECISION,
                nearest_ob_high DOUBLE PRECISION,
                nearest_fvg_direction VARCHAR(16),
                nearest_fvg_low DOUBLE PRECISION,
                nearest_fvg_high DOUBLE PRECISION,
                smc_summary TEXT,
                detail TEXT,
                created_at TEXT,
                updated_at TEXT,
                UNIQUE (code, trade_date, market_type, period)
            )
            """
        )
    )
    db.commit()


def test_smc_structure_events_require_date_and_roundtrip(db):
    """SMC 结构事件：须日期范围；个股/指数/板块同表往返 upsert。"""
    from sqlalchemy import text

    from backend_api.env_sync.services import export_modules
    from backend_api.env_sync.services.computed_data import import_computed_results

    _ensure_smc_structure_events_table(db)

    try:
        export_modules(db, ["smc_structure_events"])
        assert False
    except ValueError as e:
        assert "start_date" in str(e)

    seed_rows = [
        ("600519", "贵州茅台", "CN", "daily", "2024-01-02", "CHOCH", "bullish", "choch_bullish"),
        ("000001.SH", "上证指数", "CN_IDX", "daily", "2024-01-02", "BOS", "bearish", "bos_bearish"),
        ("885566", "白酒", "CN_IND", "daily", "2024-01-02", "CHOCH", "bullish", "choch_bullish"),
    ]
    for code, name, mkt, period, td, et, direction, ekey in seed_rows:
        db.execute(
            text(
                """
                INSERT INTO smc_structure_events (
                    code, name, market_type, period, trade_date,
                    event_type, direction, event_key, event_key_label,
                    close, excess_pct, price_adjust,
                    active_ob_count, open_fvg_count, smc_summary, detail,
                    created_at, updated_at
                ) VALUES (
                    :code, :name, :mkt, :period, :td,
                    :et, :direction, :ekey, :elabel,
                    :close, :excess, 'qfq',
                    1, 2, :summary, :detail,
                    :now, :now
                )
                """
            ),
            {
                "code": code,
                "name": name,
                "mkt": mkt,
                "period": period,
                "td": td,
                "et": et,
                "direction": direction,
                "ekey": ekey,
                "elabel": ekey,
                "close": 100.0,
                "excess": 1.5,
                "summary": f"{name} SMC",
                "detail": '{"obs":[]}',
                "now": "2024-01-02T10:00:00",
            },
        )
    db.commit()

    out = export_modules(
        db,
        ["smc_structure_events"],
        start_date="2024-01-01",
        end_date="2024-01-05",
    )
    bundle = out["bundles"]["computed_results"]
    rows = bundle["items"]["smc_structure_events"]
    assert len(rows) == 3
    markets = {r["market_type"] for r in rows}
    assert markets == {"CN", "CN_IDX", "CN_IND"}
    # 默认不同步重字段 detail
    assert all("detail" not in r for r in rows)

    db.execute(text("DELETE FROM smc_structure_events"))
    db.commit()
    assert db.execute(text("SELECT COUNT(*) FROM smc_structure_events")).scalar() == 0

    result = import_computed_results(db, bundle, tables={"smc_structure_events"})
    assert result["created"] + result["updated"] >= 3
    assert not result["errors"]
    assert db.execute(text("SELECT COUNT(*) FROM smc_structure_events")).scalar() == 3

    # 再导入应更新而非再增
    result2 = import_computed_results(db, bundle, tables={"smc_structure_events"})
    assert result2["created"] == 0
    assert result2["updated"] >= 3
    assert db.execute(text("SELECT COUNT(*) FROM smc_structure_events")).scalar() == 3


def test_smc_structure_events_include_detail_when_env_set(db, monkeypatch):
    from sqlalchemy import text

    from backend_api.env_sync.services import export_modules

    _ensure_smc_structure_events_table(db)
    db.execute(
        text(
            """
            INSERT INTO smc_structure_events (
                code, name, market_type, period, trade_date,
                event_type, direction, event_key, price_adjust,
                active_ob_count, open_fvg_count, detail, created_at, updated_at
            ) VALUES (
                '600519', '贵州茅台', 'CN', 'daily', '2024-02-01',
                'CHOCH', 'bullish', 'choch_bullish', 'qfq',
                0, 0, '{"obs":[1]}', '2024-02-01T10:00:00', '2024-02-01T10:00:00'
            )
            """
        )
    )
    db.commit()
    monkeypatch.setenv("ENV_SYNC_SMC_INCLUDE_DETAIL", "1")
    out = export_modules(
        db,
        ["smc_structure_events"],
        start_date="2024-02-01",
        end_date="2024-02-01",
    )
    rows = out["bundles"]["computed_results"]["items"]["smc_structure_events"]
    assert len(rows) == 1
    assert "detail" in rows[0]


def test_computed_results_require_date_and_roundtrip(db):
    from datetime import date

    from backend_api.env_sync.services import export_modules
    from backend_api.env_sync.services.computed_data import import_computed_results
    from backend_api.models import (
        BoardFundFlowDaily,
        GMSSignalTrace,
        GMSStrategyConfig,
        RSRatings,
        StockRecommendBrief,
    )

    try:
        export_modules(db, ["rs_ratings"])
        assert False
    except ValueError as e:
        assert "start_date" in str(e)

    db.add(
        GMSStrategyConfig(
            name="gms-default",
            config_params={"x": 1},
            is_active=True,
            is_default=True,
            precompute_enabled=True,
        )
    )
    db.flush()
    cfg = db.query(GMSStrategyConfig).filter_by(name="gms-default").one()

    db.add(
        RSRatings(
            code="000001",
            date="2024-01-02",
            market_type="CN",
            rs_rating=88,
            rs_raw=1.2,
        )
    )
    db.add(
        GMSSignalTrace(
            code="000001",
            date="2024-01-02",
            market_type="CN",
            config_id=cfg.id,
            score_total=70.0,
            left_buy_signal=True,
        )
    )
    db.add(
        BoardFundFlowDaily(
            board_kind="industry",
            board_code_source="tonghuashun",
            board_code="BK0001",
            trade_date=date(2024, 1, 2),
            board_name="银行",
            main_net_inflow=1e8,
            source="ths_fund_flow",
        )
    )
    db.add(
        StockRecommendBrief(
            horizon="daily",
            asof_date=date(2024, 1, 2),
            items_json=[{"code": "000001"}],
            market_stance="neutral",
        )
    )
    db.commit()

    out = export_modules(
        db,
        [
            "rs_ratings",
            "gms_signal_trace",
            "board_fund_flow_daily",
            "stock_recommend_brief",
        ],
        start_date="2024-01-01",
        end_date="2024-01-05",
    )
    bundle = out["bundles"]["computed_results"]
    assert len(bundle["items"]["rs_ratings"]) == 1
    assert bundle["items"]["gms_signal_trace"][0]["config_name"] == "gms-default"
    assert len(bundle["items"]["board_fund_flow_daily"]) == 1
    assert len(bundle["items"]["stock_recommend_brief"]) == 1

    db.query(RSRatings).delete()
    db.query(GMSSignalTrace).delete()
    db.query(BoardFundFlowDaily).delete()
    db.query(StockRecommendBrief).delete()
    db.commit()

    result = import_computed_results(db, bundle)
    assert result["created"] >= 4
    assert db.query(RSRatings).count() == 1
    assert db.query(GMSSignalTrace).count() == 1
    assert db.query(BoardFundFlowDaily).count() == 1
    assert db.query(StockRecommendBrief).count() == 1
    # 再导入应更新而非再增
    result2 = import_computed_results(db, bundle)
    assert result2["created"] == 0
    assert result2["updated"] >= 4
    assert db.query(RSRatings).count() == 1


def test_sepa_and_cupb_signal_roundtrip(db):
    """SEPA 勾选同时带上 scan；CUPB 按配置名落到本地 config_id。"""
    from datetime import date

    from backend_api.env_sync.services import export_modules
    from backend_api.env_sync.services.computed_data import import_computed_results
    from backend_api.models import (
        CupbSignalTrace,
        CupbStrategyConfig,
        SEPASignalScan,
        SEPASignalTrace,
    )

    db.add(
        CupbStrategyConfig(
            name="cupb-default",
            config_params={"depth": 0.3},
            is_active=True,
            is_default=True,
        )
    )
    db.flush()
    cfg = db.query(CupbStrategyConfig).filter_by(name="cupb-default").one()
    db.add(
        CupbSignalTrace(
            code="000001",
            trade_date=date(2026, 11, 17),
            config_id=cfg.id,
            name="平安银行",
            status="confirmed",
            last_close=12.3,
        )
    )
    db.add(
        SEPASignalTrace(
            code="000001",
            trade_date=date(2026, 11, 17),
            name="平安银行",
            tier="A",
            vcp_status="ready",
            score=80.0,
            row_data={"code": "000001", "vcp_status": "ready"},
        )
    )
    db.add(
        SEPASignalScan(
            trade_date=date(2026, 11, 17),
            universe=100,
            hit_count=1,
            funnel={"ready": 1},
            pool={"min_avg_amount": 1},
        )
    )
    db.commit()

    out = export_modules(
        db,
        ["sepa_signal_trace", "cupb_signal_trace"],
        start_date="2026-11-17",
        end_date="2026-11-17",
    )
    bundle = out["bundles"]["computed_results"]
    assert bundle["items"]["sepa_signal_trace"][0]["vcp_status"] == "ready"
    assert bundle["items"]["sepa_signal_scan"][0]["universe"] == 100
    assert bundle["items"]["cupb_signal_trace"][0]["config_name"] == "cupb-default"

    db.query(CupbSignalTrace).delete()
    db.query(SEPASignalTrace).delete()
    db.query(SEPASignalScan).delete()
    db.query(CupbStrategyConfig).delete()
    db.commit()
    db.add(
        CupbStrategyConfig(
            name="cupb-default",
            config_params={"depth": 0.3},
            is_active=True,
            is_default=True,
        )
    )
    db.commit()
    new_cfg = db.query(CupbStrategyConfig).filter_by(name="cupb-default").one()

    result = import_computed_results(
        db,
        bundle,
        tables={"sepa_signal_trace", "cupb_signal_trace"},
    )
    assert result["errors"] == []
    assert result["created"] == 3
    saved = db.query(CupbSignalTrace).one()
    assert saved.config_id == new_cfg.id
    assert saved.status == "confirmed"
    scan = db.query(SEPASignalScan).one()
    assert scan.hit_count == 1
    assert db.query(SEPASignalTrace).one().vcp_status == "ready"

    again = import_computed_results(
        db,
        bundle,
        tables={"sepa_signal_trace", "cupb_signal_trace"},
    )
    assert again["created"] == 0
    assert again["updated"] == 3
    assert db.query(SEPASignalTrace).count() == 1
    assert db.query(CupbSignalTrace).count() == 1


def test_import_market_review_json_fields(db):
    """复盘 jsonb 列须序列化后再写入，避免 PostgreSQL can't adapt dict / text[] 错型。"""
    import json

    from sqlalchemy import text

    from backend_api.env_sync.bundle import empty_result
    from backend_api.env_sync.services.computed_data import (
        MAINLINE_FIELDS,
        MAINLINE_JSON_FIELDS,
        REVIEW_FIELDS,
        REVIEW_JSON_FIELDS,
        _import_raw_upsert,
        _json_bind,
    )

    assert isinstance(_json_bind({"a": 1}), str)
    assert json.loads(_json_bind(["涨幅Top15"])) == ["涨幅Top15"]
    assert _json_bind(None) is None

    db.execute(
        text(
            """
            CREATE TABLE IF NOT EXISTS market_daily_review (
                trade_date VARCHAR(10) PRIMARY KEY,
                vol_trillion FLOAT,
                limit_up_count INTEGER,
                cb_count INTEGER,
                height INTEGER,
                prev_cb_return FLOAT,
                lo_value FLOAT,
                hi_value FLOAT,
                sp_value FLOAT,
                lo_percentile FLOAT,
                hi_percentile FLOAT,
                sp_percentile FLOAT,
                limit_source VARCHAR(32),
                hard_gates TEXT,
                season VARCHAR(16),
                season_detail TEXT,
                rules_json TEXT,
                mainline_json TEXT,
                viewpoint_md TEXT,
                advice_md TEXT,
                viewpoint_override BOOLEAN DEFAULT 0,
                advice_override BOOLEAN DEFAULT 0,
                computed_at TIMESTAMP,
                updated_at TIMESTAMP
            )
            """
        )
    )
    db.execute(
        text(
            """
            CREATE TABLE IF NOT EXISTS market_daily_mainline_hits (
                trade_date VARCHAR(10) NOT NULL,
                board_type VARCHAR(16) NOT NULL,
                board_code VARCHAR(32) NOT NULL,
                board_name VARCHAR(100),
                hit BOOLEAN NOT NULL DEFAULT 1,
                hit_reasons TEXT,
                change_percent FLOAT,
                limit_up_count INTEGER,
                net_inflow FLOAT,
                created_at TIMESTAMP,
                PRIMARY KEY (trade_date, board_type, board_code)
            )
            """
        )
    )
    db.commit()

    result = empty_result()
    _import_raw_upsert(
        db,
        "market_daily_review",
        conflict_cols=["trade_date"],
        fields=REVIEW_FIELDS,
        rows=[
            {
                "trade_date": "2026-09-30",
                "vol_trillion": 1.44,
                "limit_up_count": 52,
                "cb_count": 12,
                "height": 7,
                "hard_gates": {"rate": "1/5", "passed": 1},
                "season": "夏",
                "season_detail": {"season": "夏", "cb": 12},
                "rules_json": {"tape": {"label": "平量观察"}},
                "mainline_json": {"rows": [], "count": 0},
                "viewpoint_md": "test",
                "advice_md": "test",
                "viewpoint_override": False,
                "advice_override": False,
                "computed_at": "2026-09-30 15:52:36",
                "updated_at": "2026-09-30 15:52:36",
            }
        ],
        result=result,
        json_fields=set(REVIEW_JSON_FIELDS),
    )
    assert not result["errors"], result["errors"]

    _import_raw_upsert(
        db,
        "market_daily_mainline_hits",
        conflict_cols=["trade_date", "board_type", "board_code"],
        fields=MAINLINE_FIELDS,
        rows=[
            {
                "trade_date": "2026-09-30",
                "board_type": "concept",
                "board_code": "885927",
                "board_name": "CRO概念",
                "hit": True,
                "hit_reasons": ["涨幅Top15", "资金流Top10"],
                "change_percent": 3.4,
                "created_at": "2026-09-30 15:52:31",
            }
        ],
        result=result,
        json_fields=set(MAINLINE_JSON_FIELDS),
    )
    assert not result["errors"], result["errors"]

    hg = db.execute(
        text("SELECT hard_gates FROM market_daily_review WHERE trade_date = '2026-09-30'")
    ).scalar()
    hr = db.execute(
        text(
            "SELECT hit_reasons FROM market_daily_mainline_hits "
            "WHERE trade_date = '2026-09-30' AND board_code = '885927'"
        )
    ).scalar()
    assert json.loads(hg)["rate"] == "1/5"
    assert json.loads(hr) == ["涨幅Top15", "资金流Top10"]


def test_iter_computed_results_push_chunks():
    from backend_api.env_sync.services.computed_data import (
        iter_computed_results_push_chunks,
    )

    bundle = {
        "module": "computed_results",
        "items": {
            "rs_ratings": [{"code": f"{i:06d}", "date": "2024-01-02"} for i in range(5)],
            "stock_recommend_brief": [
                {"horizon": "daily", "asof_date": "2024-01-02"},
                {"horizon": "weekly", "asof_date": "2024-01-02"},
            ],
        },
    }
    parts = iter_computed_results_push_chunks(bundle, chunk_rows=3)
    assert len(parts) == 3  # rs 3+2, brief 2
    assert sum(len((p["items"].get("rs_ratings") or [])) for p in parts) == 5


def test_iter_adj_factor_push_chunks():
    from backend_api.env_sync.services.market_data import iter_adj_factor_push_chunks

    rows = [
        {
            "code": "000001",
            "trade_date": "2024-01-01",
            "source": "sina",
            "adj_factor": 1.0 + i * 0.01,
        }
        for i in range(25)
    ]
    bundle = {
        "module": "adj_factors",
        "items": {"stock_adj_factor": rows},
        "date_range": {"mode": "full"},
    }
    parts = iter_adj_factor_push_chunks(bundle, chunk_rows=10)
    assert len(parts) == 3
    assert len(parts[0]["items"]["stock_adj_factor"]) == 10
    assert len(parts[2]["items"]["stock_adj_factor"]) == 5
    assert parts[1]["chunk"]["offset"] == 10
    assert parts[1]["chunk"]["total"] == 25
    assert iter_adj_factor_push_chunks(bundle, chunk_rows=100) == [bundle]


def test_iter_board_data_push_chunks():
    from backend_api.env_sync.services.market_data import iter_board_data_push_chunks

    bundle = {
        "module": "board_data",
        "items": {
            "industry_board_basic_info": [
                {"board_code": "BK0001", "board_name": "银行", "trade_observe_flag": False}
            ],
            "industry_board_constituents": [
                {"board_code": "BK0001", "stock_code": f"{i:06d}", "stock_name": "x"}
                for i in range(25)
            ],
            "concept_board_constituents": [
                {"board_code": "BK1001", "stock_code": f"{i:06d}", "stock_name": "y"}
                for i in range(5)
            ],
        },
    }
    parts = iter_board_data_push_chunks(bundle, chunk_rows=10)
    assert len(parts) == 4  # industry 3 chunks + concept 1
    assert "industry_board_basic_info" in parts[0]["items"]
    assert len(parts[0]["items"]["industry_board_constituents"]) == 10
    assert "industry_board_basic_info" not in parts[1]["items"]
    assert parts[-1]["items"]["concept_board_constituents"]
    assert iter_board_data_push_chunks(bundle, chunk_rows=1000)[0]["items"][
        "industry_board_basic_info"
    ]


def test_push_board_bundle_adaptive_splits_on_502(monkeypatch):
    from backend_api.env_sync import admin_routes
    from backend_api.env_sync.remote_http import RemoteResponse

    calls = {"sizes": []}

    def fake_post(url, *, headers=None, json_body=None, timeout=30.0):
        items = json_body["bundles"]["board_data"]["items"]
        n = sum(len(v) for v in items.values() if isinstance(v, list))
        calls["sizes"].append(n)
        if n > 80:
            return RemoteResponse(status_code=502, text="bad gateway")
        return RemoteResponse(
            status_code=200,
            text='{"results":{"board_data":{"created":0,"updated":%d,"skipped":0,"errors":[]}}}'
            % n,
        )

    monkeypatch.setattr(admin_routes.remote_http, "post", fake_post)
    merged: dict = {}
    batches: list = []
    rows = [
        {"board_code": "BK0001", "stock_code": f"{i:06d}", "stock_name": "x"}
        for i in range(200)
    ]
    admin_routes._push_bundle_adaptive(
        url="https://example.test/api/env-sync/v1/import",
        headers={},
        batch_mods=["industry_board_constituents"],
        bundle_key="board_data",
        bundle_data={
            "module": "board_data",
            "items": {"industry_board_constituents": rows},
        },
        label="board_data[1/1]",
        merged_results=merged,
        push_batches=batches,
    )
    assert merged["board_data"]["updated"] == 200
    assert len(batches) >= 2


def test_export_modules_undated_board_does_not_raise(db):
    """不带日期的板块导出不能在收尾引用未定义的 has_adj。"""
    from backend_api.env_sync.services import export_modules

    payload = export_modules(
        db, ["industry_board_basic_info", "industry_board_constituents"]
    )
    assert "board_data" in (payload.get("bundles") or {})


def test_export_board_keeps_constituents_when_basic_table_missing(db):
    """基础信息表查询失败必须 rollback，不能让成分股导出整单失败。"""
    from sqlalchemy import text

    from backend_api.env_sync.services.market_data import export_board_data

    db.execute(
        text(
            "INSERT INTO industry_board_constituents (board_code, stock_code, stock_name) "
            "VALUES ('BK0001', '000001', '平安银行')"
        )
    )
    db.commit()
    bundle = export_board_data(
        db,
        tables={"industry_board_basic_info", "industry_board_constituents"},
        env_label="test",
    )
    rows = bundle["items"]["industry_board_constituents"]
    assert rows and rows[0]["stock_code"] == "000001"
    warnings = bundle.get("export_warnings") or []
    assert any("industry_board_basic_info" in w for w in warnings)


def test_export_board_skips_missing_constituent_table(db):
    from sqlalchemy import text

    from backend_api.env_sync.services.market_data import export_board_data

    # ORM 模型会建表；删掉后再导出，应记警告而不是抛异常。
    db.execute(text("DROP TABLE index_board_constituents"))
    db.commit()
    bundle = export_board_data(
        db,
        tables={"index_board_constituents"},
        env_label="test",
    )
    assert bundle["items"]["index_board_constituents"] == []
    assert any("表不存在" in w for w in (bundle.get("export_warnings") or []))


def test_import_board_preserves_tonghuashun_source(db):
    """同步必须写入 board_code_source；空值不得落成 NULL（UI 会显示成东方财富）。"""
    from sqlalchemy import text

    from backend_api.env_sync.services.market_data import import_board_data

    db.execute(
        text(
            """
            CREATE TABLE IF NOT EXISTS concept_board_basic_info (
                board_code TEXT PRIMARY KEY,
                board_name TEXT,
                trade_observe_flag BOOLEAN DEFAULT 0,
                frontend_visible_flag BOOLEAN DEFAULT 1,
                board_code_source TEXT
            )
            """
        )
    )
    db.commit()

    bundle = {
        "module": "board_data",
        "items": {
            "concept_board_basic_info": [
                {
                    "board_code": "886064",
                    "board_name": "光纤概念",
                    "trade_observe_flag": False,
                    "frontend_visible_flag": True,
                    "board_code_source": "tonghuashun",
                },
                {
                    "board_code": "BK1665",
                    "board_name": "光纤概念",
                    "trade_observe_flag": False,
                    "board_code_source": "eastmoney",
                },
                {
                    "board_code": "886099",
                    "board_name": "无来源板",
                    "trade_observe_flag": False,
                },
            ]
        },
    }
    result = import_board_data(db, bundle, tables={"concept_board_basic_info"})
    assert not result.get("errors")

    rows = {
        r[0]: r[1]
        for r in db.execute(
            text(
                "SELECT board_code, board_code_source FROM concept_board_basic_info"
            )
        ).fetchall()
    }
    assert rows["886064"] == "tonghuashun"
    assert rows["BK1665"] == "eastmoney"
    assert rows["886099"] == "tonghuashun"  # 空值默认同花顺，非东方财富 LEGACY


def test_push_adj_rows_adaptive_splits_on_502(monkeypatch):
    from backend_api.env_sync import admin_routes
    from backend_api.env_sync.remote_http import RemoteResponse

    calls = {"n": 0, "sizes": []}

    def fake_post(url, *, headers=None, json_body=None, timeout=30.0):
        calls["n"] += 1
        rows = json_body["bundles"]["adj_factors"]["items"]["stock_adj_factor"]
        calls["sizes"].append(len(rows))
        if len(rows) > 80:
            return RemoteResponse(status_code=502, text="bad gateway")
        return RemoteResponse(
            status_code=200,
            text='{"results":{"adj_factors":{"created":%d,"updated":0,"skipped":0,"errors":[]}}}'
            % len(rows),
        )

    monkeypatch.setattr(admin_routes.remote_http, "post", fake_post)
    merged: dict = {}
    batches: list = []
    rows = [{"code": "000001", "trade_date": "2024-01-01", "source": "sina", "adj_factor": 1.0}] * 200
    admin_routes._push_adj_rows_adaptive(
        url="https://example.test/api/env-sync/v1/import",
        headers={},
        batch_mods=["stock_adj_factor"],
        base_bundle={"module": "adj_factors", "items": {}},
        rows=rows,
        label="adj_factors[1/1]",
        merged_results=merged,
        push_batches=batches,
    )
    assert merged["adj_factors"]["created"] == 200
    assert any(s > 80 for s in calls["sizes"])  # 先大后拆
    assert all(s <= 80 for s in calls["sizes"] if s != 200) or max(
        s for s in calls["sizes"] if s <= 80
    ) <= 80
    assert len(batches) >= 2


def test_adj_factors_full_and_long_range_roundtrip(db):
    from datetime import date

    from backend_api.env_sync.services import export_modules
    from backend_api.env_sync.services.market_data import (
        DEFAULT_ADJ_FACTOR_MAX_DAYS,
        import_adj_factors,
        validate_date_range,
    )
    from backend_api.models import StockAdjFactor

    db.add(
        StockAdjFactor(
            code="000001",
            trade_date=date(2024, 1, 2),
            source="sina",
            adj_factor=1.25,
        )
    )
    db.add(
        StockAdjFactor(
            code="000001",
            trade_date=date(2024, 1, 10),
            source="sina",
            adj_factor=1.3,
        )
    )
    db.commit()

    # 不填日期 = 全库
    full = export_modules(db, ["stock_adj_factor"])
    assert full.get("date_range", {}).get("mode") == "full"
    full_rows = full["bundles"]["adj_factors"]["items"]["stock_adj_factor"]
    assert len(full_rows) == 2

    # 按区间过滤
    out = export_modules(
        db,
        ["stock_adj_factor"],
        start_date="2024-01-01",
        end_date="2024-01-05",
    )
    rows = out["bundles"]["adj_factors"]["items"]["stock_adj_factor"]
    assert len(rows) == 1
    assert rows[0]["trade_date"] == "2024-01-02"
    assert rows[0]["source"] == "sina"
    assert abs(float(rows[0]["adj_factor"]) - 1.25) < 1e-9

    # 10 年以上区间允许（默认约 11 年）
    validate_date_range(
        "2015-01-01",
        "2025-12-31",
        require=False,
        max_days=DEFAULT_ADJ_FACTOR_MAX_DAYS,
        label="复权因子",
    )
    long_out = export_modules(
        db,
        ["stock_adj_factor"],
        start_date="2015-01-01",
        end_date="2025-12-31",
    )
    assert len(long_out["bundles"]["adj_factors"]["items"]["stock_adj_factor"]) == 2

    db.query(StockAdjFactor).delete()
    db.commit()
    result = import_adj_factors(db, out["bundles"]["adj_factors"])
    assert result["created"] == 1
    row = db.query(StockAdjFactor).filter_by(code="000001").first()
    assert row is not None
    assert abs(row.adj_factor - 1.25) < 1e-9

    # 再次导入应更新
    rows[0]["adj_factor"] = 1.5
    result2 = import_adj_factors(db, out["bundles"]["adj_factors"])
    assert result2["updated"] == 1
    assert abs(db.query(StockAdjFactor).filter_by(code="000001").first().adj_factor - 1.5) < 1e-9


def test_stock_basic_roundtrip(db):
    from backend_api.env_sync.services.market_data import export_stock_basic, import_stock_basic
    from backend_api.models import StockBasicInfo

    db.add(StockBasicInfo(code="000001", name="平安银行", industry="银行"))
    db.commit()
    bundle = export_stock_basic(db, tables={"stock_basic_info"})
    db.query(StockBasicInfo).delete()
    db.commit()
    result = import_stock_basic(db, bundle, tables={"stock_basic_info"})
    assert result["created"] == 1
    row = db.query(StockBasicInfo).filter_by(code="000001").first()
    assert row is not None
    assert row.name == "平安银行"


def test_permissions_resources_roundtrip(db):
    from backend_api.env_sync.services import export_modules, import_modules
    from backend_api.env_sync.services.permissions_resources import (
        export_permissions_resources,
        import_permissions_resources,
    )
    from backend_api.models import FrontendPermission, FrontendRole, RolePermission

    db.add(
        FrontendPermission(
            code="menu.root",
            name="根菜单",
            level=1,
            parent_code=None,
            channel_code=None,
            sort_order=1,
            is_active=True,
        )
    )
    db.add(
        FrontendPermission(
            code="menu.child",
            name="子菜单",
            level=2,
            parent_code="menu.root",
            channel_code="web",
            sort_order=2,
            is_active=True,
        )
    )
    role = FrontendRole(
        code="standard",
        name="标准用户",
        description="desc",
        is_system=True,
    )
    db.add(role)
    db.flush()
    root = db.query(FrontendPermission).filter_by(code="menu.root").first()
    child = db.query(FrontendPermission).filter_by(code="menu.child").first()
    db.add(RolePermission(role_id=role.id, permission_id=root.id))
    db.add(RolePermission(role_id=role.id, permission_id=child.id))
    db.commit()

    bundle = export_permissions_resources(db)
    assert len(bundle["items"]["frontend_permissions"]) == 2
    assert len(bundle["items"]["frontend_roles"]) == 1
    assert len(bundle["items"]["role_permissions"]) == 2
    assert bundle["items"]["role_permissions"][0]["role_code"] == "standard"

    # 清空后整包导入
    db.query(RolePermission).delete()
    db.query(FrontendPermission).delete()
    db.query(FrontendRole).delete()
    db.commit()

    result = import_permissions_resources(db, bundle)
    assert result["created"] >= 3  # 2 perms + 1 role + links
    assert db.query(FrontendPermission).count() == 2
    assert db.query(FrontendRole).filter_by(code="standard").first() is not None
    assert db.query(RolePermission).count() == 2

    # upsert：改名后再次导入应 updated
    bundle["items"]["frontend_permissions"][0]["name"] = "根菜单改"
    result2 = import_permissions_resources(
        db, bundle, tables=["frontend_permissions"]
    )
    assert result2["updated"] >= 1
    assert (
        db.query(FrontendPermission).filter_by(code="menu.root").first().name
        == "根菜单改"
    )

    # 编排层：仅勾选权限模块
    out = export_modules(db, ["frontend_permissions", "frontend_roles"])
    assert "permissions_resources" in out["bundles"]
    assert "role_permissions" not in out["bundles"]["permissions_resources"]["items"]
    imported = import_modules(
        db,
        out["bundles"],
        modules=["frontend_permissions", "frontend_roles"],
    )
    assert "permissions_resources" in imported["results"]


def test_verify_sync_key_hash(db):
    raw = "test-secret-key-abc"
    db.add(
        EnvSyncServerConfig(
            id=1,
            enabled=True,
            sync_key_hash=hash_sync_key(raw),
            key_hint="test",
            updated_at=datetime.now(),
        )
    )
    db.commit()
    assert verify_sync_key(db, raw) is True
    assert verify_sync_key(db, "wrong") is False
    assert verify_sync_key(db, "") is False


def test_verify_multiple_server_keys(db):
    db.add(EnvSyncServerConfig(id=1, enabled=True, updated_at=datetime.now()))
    db.commit()
    out1 = add_server_key(db, label="dev", sync_key="multi-key-one")
    out2 = add_server_key(db, label="office", sync_key="multi-key-two")
    assert out1["key"]["label"] == "dev"
    assert out2["key"]["label"] == "office"
    assert verify_sync_key(db, "multi-key-one") is True
    assert verify_sync_key(db, "multi-key-two") is True
    assert verify_sync_key(db, "multi-key-other") is False

    pub = get_server_config_public(db)
    assert pub["key_count"] == 2
    assert len(pub["keys"]) == 2

    delete_server_key(db, out1["key"]["id"])
    assert verify_sync_key(db, "multi-key-one") is False
    assert verify_sync_key(db, "multi-key-two") is True
    assert db.query(EnvSyncServerKey).count() == 1


def test_gateway_requires_key(db):
    app = FastAPI()
    app.include_router(gateway_router)

    def _db():
        try:
            yield db
        finally:
            pass

    app.dependency_overrides[get_db] = _db
    client = TestClient(app)
    res = client.get("/api/env-sync/v1/health")
    assert res.status_code == 401

    db.add(
        EnvSyncServerConfig(
            id=1,
            enabled=True,
            sync_key_hash=hash_sync_key("k1"),
            updated_at=datetime.now(),
        )
    )
    db.commit()
    res2 = client.get(
        "/api/env-sync/v1/health",
        headers={"Authorization": "Bearer k1"},
    )
    assert res2.status_code == 200
    assert res2.json()["success"] is True

    add_server_key(db, label="second", sync_key="k2")
    res3 = client.get(
        "/api/env-sync/v1/health",
        headers={"X-Env-Sync-Key": "k2"},
    )
    assert res3.status_code == 200


def test_strategy_import_by_name(db):
    db.add(
        GMSStrategyConfig(
            name="default",
            config_params={"a": 1},
            is_active=True,
            is_default=True,
            created_at=datetime.now(),
            updated_at=datetime.now(),
        )
    )
    db.commit()
    bundle = {
        "module": "strategy_configs",
        "items": {
            "gms_strategy_configs": [
                {
                    "name": "default",
                    "config_params": {"a": 2},
                    "is_active": True,
                    "is_default": True,
                },
                {
                    "name": "v2",
                    "config_params": {"b": 3},
                    "is_active": True,
                    "is_default": False,
                },
            ],
            "urt_strategy_configs": [],
            "rpe_strategy_configs": [],
            "sbbr_strategy_configs": [],
            "gms_runtime_config": [],
        },
    }
    result = import_strategy_configs(db, bundle)
    assert result["updated"] >= 1
    assert result["created"] >= 1
    row = db.query(GMSStrategyConfig).filter_by(name="default").first()
    assert row.config_params["a"] == 2
    assert db.query(GMSStrategyConfig).filter_by(name="v2").first() is not None

    exported = export_strategy_configs(db)
    assert "gms_strategy_configs" in exported["items"]


def test_observe_skips_missing_user(db):
    db.add(
        User(
            id=1,
            username="alice",
            email="a@example.com",
            password_hash="x",
            role="user",
            status="active",
        )
    )
    db.commit()
    bundle = {
        "module": "trade_observe",
        "items": {
            "urt_trade_observe_stocks": [
                {
                    "username": "alice",
                    "market": "CN",
                    "code": "000001",
                    "name": "平安银行",
                },
                {
                    "username": "nobody",
                    "market": "CN",
                    "code": "000002",
                    "name": "万科",
                },
            ]
        },
    }
    result = import_trade_observe(db, bundle)
    assert result["created"] == 1
    assert result["skipped"] >= 1
    assert db.query(UrtTradeObserveStock).count() == 1


def test_admin_pull_mocks_remote(db):
    app = FastAPI()
    app.include_router(admin_router)

    admin = MagicMock()
    admin.id = 9
    admin.username = "admin"
    app.dependency_overrides[get_current_admin] = lambda: admin

    def _db():
        try:
            yield db
        finally:
            pass

    app.dependency_overrides[get_db] = _db

    from backend_api.models import EnvSyncClientConfig

    db.add(
        EnvSyncClientConfig(
            id=1,
            enabled=True,
            prod_base_url="http://prod.example",
            sync_key="secret",
            updated_at=datetime.now(),
        )
    )
    db.commit()

    fake_export = {
        "success": True,
        "modules": ["strategy_configs"],
        "bundles": {
            "strategy_configs": {
                "module": "strategy_configs",
                "items": {
                    "gms_strategy_configs": [
                        {
                            "name": "pulled",
                            "config_params": {},
                            "is_active": True,
                            "is_default": False,
                        }
                    ],
                    "urt_strategy_configs": [],
                    "rpe_strategy_configs": [],
                    "sbbr_strategy_configs": [],
                    "gms_runtime_config": [],
                },
            }
        },
    }

    class FakeResp:
        status_code = 200

        def json(self):
            return fake_export

        text = ""

    with patch(
        "backend_api.env_sync.admin_routes.remote_http.get",
        return_value=FakeResp(),
    ):
        client = TestClient(app)
        res = client.post(
            "/api/admin/env-sync/pull",
            json={"modules": ["strategy_configs"]},
        )
        assert res.status_code == 200, res.text
        assert res.json()["success"] is True
        assert db.query(GMSStrategyConfig).filter_by(name="pulled").first() is not None


def test_admin_push_filters_modules_per_bundle(db):
    """Push 分批时 modules 只含当前 bundle 细项，且含 permissions_resources。"""
    from backend_api.models import EnvSyncClientConfig, FrontendPermission

    app = FastAPI()
    app.include_router(admin_router)

    admin = MagicMock()
    admin.id = 9
    admin.username = "admin"
    app.dependency_overrides[get_current_admin] = lambda: admin

    def _db():
        try:
            yield db
        finally:
            pass

    app.dependency_overrides[get_db] = _db

    db.add(
        EnvSyncClientConfig(
            id=1,
            enabled=True,
            prod_base_url="http://prod.example",
            sync_key="secret",
            updated_at=datetime.now(),
        )
    )
    db.add(
        FrontendPermission(
            code="menu.root",
            name="根",
            level=1,
            parent_code=None,
            channel_code=None,
            sort_order=1,
            is_active=True,
        )
    )
    db.add(
        GMSStrategyConfig(
            name="push-cfg",
            config_params={},
            is_active=True,
            is_default=False,
        )
    )
    db.commit()

    posted = []

    class FakeResp:
        status_code = 200
        text = ""

        def json(self):
            return {"success": True, "results": {"ok": True}}

    def _fake_post(url, headers=None, json_body=None, timeout=None):
        posted.append(json_body)
        return FakeResp()

    with patch(
        "backend_api.env_sync.admin_routes.remote_http.post",
        side_effect=_fake_post,
    ):
        client = TestClient(app)
        res = client.post(
            "/api/admin/env-sync/push",
            json={
                "modules": [
                    "gms_strategy_configs",
                    "frontend_permissions",
                ]
            },
        )
        assert res.status_code == 200, res.text
        assert res.json()["success"] is True

    assert len(posted) == 2
    by_bundle = {next(iter(p["bundles"].keys())): p for p in posted}
    assert "strategy_configs" in by_bundle
    assert "permissions_resources" in by_bundle
    assert by_bundle["strategy_configs"]["modules"] == ["gms_strategy_configs"]
    assert by_bundle["permissions_resources"]["modules"] == ["frontend_permissions"]
    # 不得把权限细项塞进策略批次
    assert "frontend_permissions" not in (
        by_bundle["strategy_configs"]["modules"] or []
    )


def test_remote_fail_detail_unknown_module_hint():
    from backend_api.env_sync.admin_routes import _remote_fail_detail

    msg = _remote_fail_detail(
        "生产 import[permissions_resources]",
        400,
        '{"detail":"未知同步模块: frontend_permissions"}',
    )
    assert "部署" in msg
    assert "frontend_permissions" in msg


def test_remote_fail_detail_date_span_hint():
    from backend_api.env_sync.admin_routes import _remote_fail_detail

    body = '{"detail":"预计算/复盘日期跨度 368 天超过上限 366 天，请缩小范围后分批同步"}'
    msg = _remote_fail_detail("生产 export", 400, body)
    assert "368" in msg
    assert "366" in msg
    assert "分批同步" in msg


def test_remote_fail_detail_export_overflow_hint():
    from backend_api.env_sync.admin_routes import _remote_fail_detail

    body = '{"detail":"RuntimeError: export 阶段 [computed_results] 失败: OverflowError"}'
    msg = _remote_fail_detail("生产 export", 500, body)
    assert "OverflowError" in msg
    assert "异步 Pull" in msg


def test_resolve_sync_date_range_rejects_smc_over_limit():
    import pytest
    from backend_api.env_sync.services import resolve_sync_date_range

    with pytest.raises(ValueError, match="超过上限"):
        resolve_sync_date_range(
            ["smc_structure_events"],
            start_date="2025-12-01",
            end_date="2026-12-03",
        )

    ok = resolve_sync_date_range(
        ["smc_structure_events"],
        start_date="2025-12-01",
        end_date="2026-12-01",
    )
    assert ok["start"] is not None and ok["end"] is not None


def _seed_user_bundle(db):
    from backend_api.models import (
        FrontendPermission,
        FrontendRole,
        User,
        UserPermission,
        Watchlist,
        WatchlistGroup,
    )

    role = FrontendRole(code="vip", name="高级", description="d", is_system=False)
    db.add(role)
    db.flush()
    perm_keep = FrontendPermission(
        code="menu.keep",
        name="保留",
        level=1,
        sort_order=1,
        is_active=True,
    )
    perm_extra = FrontendPermission(
        code="menu.extra",
        name="额外",
        level=1,
        sort_order=2,
        is_active=True,
    )
    db.add(perm_keep)
    db.add(perm_extra)
    db.flush()
    alice = User(
        username="alice",
        email="alice@example.com",
        password_hash="hash-alice",
        role="vip",
        role_id=role.id,
        status="active",
        wechat_userid="wx-alice",
    )
    bob = User(
        username="bob",
        email="bob@example.com",
        password_hash="hash-bob",
        role="user",
        status="active",
    )
    db.add(alice)
    db.add(bob)
    db.flush()
    db.add(
        UserPermission(user_id=alice.id, permission_id=perm_extra.id, granted=True)
    )
    db.add(
        UserPermission(user_id=alice.id, permission_id=perm_keep.id, granted=False)
    )
    db.add(WatchlistGroup(user_id=alice.id, group_name="核心"))
    db.add(
        Watchlist(
            user_id=alice.id,
            stock_code="600519",
            stock_name="贵州茅台",
            group_name="核心",
        )
    )
    db.add(
        Watchlist(
            user_id=alice.id,
            stock_code="000001",
            stock_name="平安银行",
            group_name="default",
        )
    )
    db.commit()
    return role


def test_user_accounts_roundtrip_replaces_watchlist_and_password(db):
    from backend_api.env_sync.services import export_modules, import_modules
    from backend_api.env_sync.services.user_accounts import (
        export_user_accounts,
        import_user_accounts,
    )
    from backend_api.models import User, UserPermission, Watchlist, WatchlistGroup

    _seed_user_bundle(db)
    bundle = export_user_accounts(db)
    assert bundle["items"]["users"][0]["username"] == "alice"
    assert bundle["items"]["users"][0]["password_hash"] == "hash-alice"
    assert bundle["items"]["users"][0]["role_code"] == "vip"
    assert any(row["granted"] is False for row in bundle["items"]["user_permissions"])
    alice_scope = {
        row["username"]: row["count"] for row in bundle["items"]["watchlist_scope"]
    }
    assert alice_scope["alice"] == 2
    assert alice_scope["bob"] == 0

    alice = db.query(User).filter_by(username="alice").one()
    bob = db.query(User).filter_by(username="bob").one()
    alice.password_hash = "hash-local"
    alice.email = "alice-local@example.com"
    alice.wechat_userid = "wx-local"
    db.add(
        Watchlist(
            user_id=alice.id,
            stock_code="300750",
            stock_name="宁德时代",
            group_name="default",
        )
    )
    db.add(
        Watchlist(
            user_id=bob.id,
            stock_code="601318",
            stock_name="中国平安",
            group_name="default",
        )
    )
    db.add(
        User(
            username="carol",
            email="carol@example.com",
            password_hash="hash-carol",
            role="user",
            status="active",
        )
    )
    db.add(WatchlistGroup(user_id=alice.id, group_name="临时"))
    db.commit()

    result = import_user_accounts(db, bundle)
    assert result["errors"] == [] or not any(
        "不完整" in e or "占用" in e for e in result["errors"]
    )
    alice = db.query(User).filter_by(username="alice").one()
    assert alice.password_hash == "hash-alice"
    assert alice.email == "alice@example.com"
    assert alice.wechat_userid == "wx-alice"
    assert alice.role_id is not None
    codes = sorted(
        row.stock_code
        for row in db.query(Watchlist).filter_by(user_id=alice.id).all()
    )
    assert codes == ["000001", "600519"]
    groups = sorted(
        row.group_name
        for row in db.query(WatchlistGroup).filter_by(user_id=alice.id).all()
    )
    assert groups == ["核心"]
    grants = {
        db.query(UserPermission).filter_by(user_id=alice.id).count()
    }
    assert grants == {2}
    denied = (
        db.query(UserPermission)
        .filter_by(user_id=alice.id, granted=False)
        .count()
    )
    assert denied == 1
    bob = db.query(User).filter_by(username="bob").one()
    assert bob.password_hash == "hash-bob"
    assert db.query(Watchlist).filter_by(user_id=bob.id).count() == 0
    carol = db.query(User).filter_by(username="carol").one()
    assert carol.password_hash == "hash-carol"

    out = export_modules(db, ["users", "watchlist"])
    assert "user_accounts" in out["bundles"]
    assert "user_permissions" not in out["bundles"]["user_accounts"]["items"]
    imported = import_modules(
        db,
        out["bundles"],
        modules=["users", "watchlist"],
    )
    assert "user_accounts" in imported["results"]


def test_user_accounts_role_id_remapped_and_email_conflict(db):
    from backend_api.env_sync.services.user_accounts import (
        export_user_accounts,
        import_user_accounts,
    )
    from backend_api.models import FrontendRole, User

    role = _seed_user_bundle(db)
    bundle = export_user_accounts(db, tables=["users"])
    old_id = role.id
    db.query(User).delete()
    # SQLite 会复用已删除主键，先改掉旧 code 再新建同名角色，保证 id 不同
    role.code = "vip-old"
    db.flush()
    new_role = FrontendRole(code="vip", name="高级2", description="", is_system=False)
    db.add(new_role)
    db.commit()
    assert new_role.id != old_id

    result = import_user_accounts(db, bundle, tables=["users"])
    assert not any("占用" in e for e in result["errors"])
    alice = db.query(User).filter_by(username="alice").one()
    assert alice.role_id == new_role.id
    assert alice.password_hash == "hash-alice"

    # 邮箱被其他用户占用时，不改 alice，也不抢走对方邮箱
    bob = db.query(User).filter_by(username="bob").one()
    stolen = dict(bundle)
    stolen_items = dict(bundle["items"])
    users = [dict(row) for row in bundle["items"]["users"]]
    for row in users:
        if row["username"] == "alice":
            row["email"] = bob.email
            row["password_hash"] = "hash-new"
    stolen_items["users"] = users
    stolen["items"] = stolen_items
    result2 = import_user_accounts(db, stolen, tables=["users"])
    assert any("占用" in e for e in result2["errors"])
    alice = db.query(User).filter_by(username="alice").one()
    assert alice.password_hash == "hash-alice"
    assert alice.email == "alice@example.com"
    assert db.query(User).filter_by(email=bob.email).one().username == "bob"


def test_user_accounts_partial_scope_does_not_delete(db):
    from backend_api.env_sync.services.user_accounts import import_user_accounts
    from backend_api.models import User, Watchlist

    _seed_user_bundle(db)
    alice = db.query(User).filter_by(username="alice").one()
    bundle = {
        "items": {
            "watchlist": [
                {
                    "username": "alice",
                    "stock_code": "600519",
                    "stock_name": "贵州茅台改",
                    "group_name": "核心",
                }
            ],
            "watchlist_scope": [{"username": "alice", "count": 2}],
        }
    }
    result = import_user_accounts(db, bundle, tables=["watchlist"])
    assert any("不完整" in e for e in result["errors"])
    codes = sorted(
        row.stock_code
        for row in db.query(Watchlist).filter_by(user_id=alice.id).all()
    )
    assert codes == ["000001", "600519"]
    renamed = (
        db.query(Watchlist)
        .filter_by(user_id=alice.id, stock_code="600519")
        .one()
    )
    assert renamed.stock_name == "贵州茅台改"


def test_user_accounts_chunks_keep_user_together(db):
    from backend_api.env_sync.services.user_accounts import (
        export_user_accounts,
        import_user_accounts,
        iter_user_account_chunks,
    )
    from backend_api.models import User, Watchlist

    _seed_user_bundle(db)
    bundle = export_user_accounts(db)
    pieces = iter_user_account_chunks(bundle, chunk_rows=1)
    assert len(pieces) >= 2
    for piece in pieces:
        items = piece["items"]
        scope = {
            row["username"]: row["count"]
            for row in items.get("watchlist_scope") or []
        }
        grouped = {}
        for row in items.get("watchlist") or []:
            grouped.setdefault(row["username"], 0)
            grouped[row["username"]] += 1
        for name, count in scope.items():
            assert grouped.get(name, 0) == count

    alice = db.query(User).filter_by(username="alice").one()
    db.add(
        Watchlist(
            user_id=alice.id,
            stock_code="300750",
            stock_name="宁德时代",
            group_name="default",
        )
    )
    db.commit()
    for piece in pieces:
        import_user_accounts(db, piece)
    codes = sorted(
        row.stock_code
        for row in db.query(Watchlist).filter_by(user_id=alice.id).all()
    )
    assert codes == ["000001", "600519"]
    assert db.query(User).filter_by(username="bob").one() is not None


def test_catalog_includes_user_accounts_group():
    from backend_api.env_sync import catalog_for_api

    catalog = catalog_for_api()
    groups = {g["group"]: g for g in catalog["groups"]}
    assert "user_accounts" in groups
    codes = [item["code"] for item in groups["user_accounts"]["items"]]
    assert codes == ["users", "user_permissions", "watchlist_groups", "watchlist"]
    users = next(item for item in groups["user_accounts"]["items"] if item["code"] == "users")
    assert users.get("sensitive") is True
    assert "users" not in catalog["default_resources"]
