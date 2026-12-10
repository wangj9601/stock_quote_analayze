# -*- coding: utf-8 -*-
"""CSB 预计算双写：严买入 + 观察 SETUP TopN。"""

from backend_core.strategies.csb import scheduled_precompute as sp
from backend_core.data_collectors.workflow.signal_count import classify_signal_payload


def test_resolve_watch_setup_cap_default_and_override():
    assert sp.resolve_csb_watch_setup_cap() == 20
    assert sp.resolve_csb_watch_setup_cap({"watch_setup": {"cap": 10}}) == 10
    assert sp.resolve_csb_watch_setup_cap({"watch_setup": {"enabled": False}}) == 0


def test_cfg_with_watch_setup_relaxes_only_watch_knobs():
    cfg = {
        "min_score": 80,
        "channel": {"squeeze_days": 15, "min_touches": 2, "ma_squeeze_pct": 0.04},
        "dry_vol": {"dry_vol_ratio": 0.55, "lookback_short": 5},
        "watch_setup": {
            "enabled": True,
            "cap": 20,
            "channel": {"squeeze_days": 10, "min_touches": 1, "ma_squeeze_pct": 0.05},
            "dry_vol": {"dry_vol_ratio": 0.80},
        },
    }
    watch = sp.cfg_with_watch_setup(cfg)
    assert watch["min_score"] == 0.0
    assert watch["channel"]["squeeze_days"] == 10
    assert watch["channel"]["min_touches"] == 1
    assert watch["channel"]["ma_squeeze_pct"] == 0.05
    assert watch["dry_vol"]["dry_vol_ratio"] == 0.80
    assert cfg["channel"]["squeeze_days"] == 15
    assert cfg["min_score"] == 80


def test_select_watch_setup_rows_tops_and_excludes_entry_codes():
    rows = [
        {"code": "1", "setup_ok": True, "entry_signal": False, "score": 40, "signal_type": "CSB_SETUP"},
        {"code": "2", "setup_ok": True, "entry_signal": True, "score": 90, "signal_type": "CSB_PROBE"},
        {"code": "3", "setup_ok": True, "entry_signal": False, "score": 70, "signal_type": "CSB_SETUP"},
        {"code": "4", "setup_ok": False, "entry_signal": False, "score": 99, "signal_type": "CSB_SETUP"},
        {"code": "5", "setup_ok": True, "entry_signal": False, "score": 60, "signal_type": "CSB_SETUP"},
    ]
    kept = sp.select_csb_watch_setup_rows(rows, cap=2, exclude_codes={"3"})
    assert [r["code"] for r in kept] == ["5", "1"]
    assert all(r["signal_type"] == "CSB_SETUP" for r in kept)
    assert all(not r.get("entry_signal") for r in kept)


def test_daily_precompute_dual_writes_entry_and_setup(monkeypatch):
    captured = {"screens": [], "rows": None}

    class _DB:
        def close(self):
            pass

    class _CM:
        def ensure_default_row(self, db):
            return None

        def get_config(self, config_id, db=None):
            return {
                "min_score": 80,
                "channel": {"squeeze_days": 15, "min_touches": 2},
                "dry_vol": {"dry_vol_ratio": 0.55},
                "watch_setup": {
                    "enabled": True,
                    "cap": 2,
                    "channel": {"squeeze_days": 10, "min_touches": 1, "ma_squeeze_pct": 0.05},
                    "dry_vol": {"dry_vol_ratio": 0.80},
                },
            }

    class _Loader:
        def __init__(self, db):
            pass

        def resolve_effective_trade_date(self, date_s):
            return "2026-12-09"

        def list_a_share_candidates(self, limit=None):
            return [("000001", "A"), ("000002", "B"), ("000003", "C")]

    class _Engine:
        def __init__(self, loader, cfg):
            self.cfg = cfg

        def screen(self, stocks, *, as_of_end_date=None, require_entry=False, require_setup=False, max_results=None):
            captured["screens"].append(
                {
                    "min_score": self.cfg.get("min_score"),
                    "squeeze_days": (self.cfg.get("channel") or {}).get("squeeze_days"),
                    "require_entry": require_entry,
                    "require_setup": require_setup,
                }
            )
            if require_entry:
                return [
                    {
                        "code": "000001",
                        "entry_signal": True,
                        "buy_signal": True,
                        "score": 82,
                        "signal_type": "CSB_PROBE",
                        "setup_ok": True,
                    }
                ]
            return [
                {
                    "code": "000001",
                    "entry_signal": False,
                    "score": 55,
                    "signal_type": "CSB_SETUP",
                    "setup_ok": True,
                },
                {
                    "code": "000002",
                    "entry_signal": False,
                    "score": 66,
                    "signal_type": "CSB_SETUP",
                    "setup_ok": True,
                },
                {
                    "code": "000003",
                    "entry_signal": False,
                    "score": 44,
                    "signal_type": "CSB_SETUP",
                    "setup_ok": True,
                },
            ]

    def _upsert(db, *, config_id, rows):
        captured["rows"] = list(rows)
        return len(rows)

    def _mark(db, *, config_id, trade_date, extra=None):
        captured["mark"] = extra

    monkeypatch.setattr("backend_api.database.SessionLocal", lambda: _DB())
    monkeypatch.setattr("backend_core.strategies.csb.config.CSBConfigManager", _CM)
    monkeypatch.setattr("backend_core.strategies.csb.data_loader.CSBDataLoader", _Loader)
    monkeypatch.setattr("backend_core.strategies.csb.strategy_engine.CSBStrategyEngine", _Engine)
    monkeypatch.setattr("backend_core.strategies.csb.trace_store.upsert_trace_rows", _upsert)
    monkeypatch.setattr("backend_core.strategies.csb.trace_store.mark_date_scanned", _mark)
    monkeypatch.setattr(sp, "resolve_csb_trade_date", lambda db: "2026-12-09")
    monkeypatch.delenv("CSB_PRECOMPUTE_MIN_SCORE", raising=False)

    out = sp.run_csb_precompute_for_config(1)

    assert out["success"] is True
    assert out["hits"] == 1
    assert out["setup_written"] == 2
    assert out["written"] == 3
    assert [r["code"] for r in captured["rows"]] == ["000001", "000002", "000003"]
    # 000001 只保留买入行，不重复写 SETUP
    types = {r["code"]: r["signal_type"] for r in captured["rows"]}
    assert types["000001"] == "CSB_PROBE"
    assert types["000002"] == "CSB_SETUP"
    assert types["000003"] == "CSB_SETUP"
    assert len(captured["screens"]) == 2
    assert captured["screens"][0]["require_entry"] is True
    assert captured["screens"][1]["require_setup"] is True
    assert captured["screens"][1]["squeeze_days"] == 10
    assert captured["mark"]["setup_written"] == 2
    assert captured["mark"]["setup_cap"] == 2


def test_signal_count_phrase_splits_entry_and_setup():
    decision = classify_signal_payload(
        "CSB信号预计算",
        {
            "success": True,
            "hits": 1,
            "written": 3,
            "setup_written": 2,
            "entry_hits": 1,
        },
    )
    assert decision["failed"] is False
    assert "买入" in decision["message"]
    assert "观察" in decision["message"]
