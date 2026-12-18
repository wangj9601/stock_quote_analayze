# -*- coding: utf-8 -*-
"""SMC 回测 CSV：买点/回踩/出场中文 + 代码文本列。"""

from __future__ import annotations

from backend_core.strategies.smc.backtest_storage import export_trades_csv_bytes
from backend_core.strategies.smc.config import SMC_RETEST_CONFIRM


def test_export_trades_csv_uses_zh_labels_and_text_code():
    trades = [
        {
            "signal_date": "2026-01-05",
            "code": "66",
            "name": "中国长城",
            "signal_type": SMC_RETEST_CONFIRM,
            "score": 80,
            "trade_grade": "S",
            "detail": {
                "sweep_resonance": True,
                "idm_detected": True,
                "retest_pattern": "shrink_hold_bull",
            },
            "entry_date": "2026-01-06",
            "entry_price": 10.0,
            "exit_date": "2026-01-10",
            "exit_price": 9.5,
            "exit_reason": "structure_stop",
            "return_pct": -5.0,
            "max_up_pct": 1.0,
            "max_drawdown_pct": -5.0,
            "hold_days": 4,
            "is_win": False,
        }
    ]
    text = export_trades_csv_bytes(trades).decode("utf-8-sig")
    assert "回踩确认买点" in text
    assert "缩量止跌阳线" in text
    assert "结构止损" in text
    assert "SMC_RETEST_CONFIRM" not in text
    assert "shrink_hold_bull" not in text
    assert "structure_stop" not in text
    assert "\u2060000066" in text
