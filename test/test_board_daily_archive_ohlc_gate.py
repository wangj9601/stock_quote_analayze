# -*- coding: utf-8 -*-
"""行业日归档：仅完整 OHLC 才算「已入库」。"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from backend_core.data_collectors.akshare.board_daily_archive import (
    BoardDailyArchiveCollector,
)


def test_existing_boards_for_date_requires_full_ohlc():
    collector = BoardDailyArchiveCollector()
    session = MagicMock()

    def _execute(stmt, params=None):
        sql = str(stmt)
        assert "high IS NOT NULL" in sql
        assert "low IS NOT NULL" in sql
        assert "close IS NOT NULL" in sql
        # 行业表返回一行，概念表空
        if "industry_board_historical_quotes" in sql:
            return SimpleNamespace(fetchall=lambda: [SimpleNamespace(board_code="881101")])
        return SimpleNamespace(fetchall=lambda: [])

    session.execute.side_effect = _execute
    with patch(
        "backend_core.data_collectors.akshare.board_daily_archive.SessionLocal",
        return_value=session,
    ):
        codes = collector._existing_boards_for_date("2026-12-01")
    assert codes == {"881101"}
    session.close.assert_called()
