"""westock-data 兜底数据源客户端单元测试。"""

from subprocess import CompletedProcess, TimeoutExpired
from unittest.mock import patch

import pandas as pd
import pytest

from backend_core.data_collectors.westock.client import (
    WeStockCircuitOpenError,
    WeStockClient,
    WeStockError,
    WeStockUnavailableError,
    parse_markdown_table,
    to_westock_symbol,
)


SAMPLE_CN_KLINE = """
| date | open | last | high | low | volume | amount | exchange |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 2026-12-23 | 1527 | 1535.84 | 1539.75 | 1519.11 | 30461 | 4667534844 | 0.24 |
| 2026-12-22 | 1500 | 1530 | 1533 | 1494 | 37488 | 5685360000 | 0.30 |
| 2026-12-21 | 1517.17 | 1500.93 | 1526.50 | 1492.10 | 29174 | 4398780000 | 0.23 |
""".strip()


@pytest.mark.parametrize(
    "code,market,expected",
    [
        ("600519", None, "sh600519"),
        ("000001", None, "sz000001"),
        ("300750", None, "sz300750"),
        ("830799", None, "bj830799"),
        ("00700", None, "hk00700"),
        ("700", "HK", "hk00700"),
        ("000001.SZ", None, "sz000001"),
        ("600519.SH", None, "sh600519"),
        ("sh600519", None, "sh600519"),
        ("HK00700", None, "hk00700"),
        ("AAPL", "US", "usAAPL"),
        ("usAAPL", None, "usAAPL"),
    ],
)
def test_to_westock_symbol(code, market, expected):
    assert to_westock_symbol(code, market=market) == expected


def test_parse_markdown_table():
    rows = parse_markdown_table(SAMPLE_CN_KLINE)
    assert len(rows) == 3
    assert rows[0]["date"] == "2026-12-23"
    assert rows[0]["last"] == "1535.84"
    assert parse_markdown_table("数据为空") == []
    assert parse_markdown_table("") == []


def test_fetch_kline_df_normalizes_and_computes_changes():
    client = WeStockClient({"enabled": True, "max_retries": 1, "max_calls_per_run": 10})
    mock_proc = CompletedProcess(args=[], returncode=0, stdout=SAMPLE_CN_KLINE, stderr="")
    with patch("backend_core.data_collectors.westock.client.subprocess.run", return_value=mock_proc):
        df = client.fetch_kline_df("600519", period="day", limit=3)

    assert list(df["日期"]) == ["2026-12-21", "2026-12-22", "2026-12-23"]
    assert df.loc[2, "开盘"] == 1527.0
    assert df.loc[2, "收盘"] == 1535.84
    assert df.loc[2, "成交量"] == 30461.0
    assert df.loc[2, "成交额"] == 4667534844.0
    assert df.loc[2, "换手率"] == 0.24
    assert pd.isna(df.loc[0, "涨跌幅"])
    assert df.loc[2, "涨跌额"] == pytest.approx(5.84, abs=1e-4)
    assert df.loc[2, "涨跌幅"] == pytest.approx(0.38, abs=1e-2)
    assert df.loc[2, "振幅"] == pytest.approx((1539.75 - 1519.11) / 1530.0 * 100, abs=0.05)


def test_fetch_kline_df_date_filter():
    client = WeStockClient({"enabled": True, "max_retries": 1})
    mock_proc = CompletedProcess(args=[], returncode=0, stdout=SAMPLE_CN_KLINE, stderr="")
    with patch("backend_core.data_collectors.westock.client.subprocess.run", return_value=mock_proc):
        df = client.fetch_kline_df("600519", start_date="20261223", end_date="20261223")

    assert len(df) == 1
    assert df.loc[0, "日期"] == "2026-12-23"
    # 过滤前已计算涨跌幅，因此单日过滤仍保留有效涨跌幅
    assert df.loc[0, "涨跌幅"] == pytest.approx(0.38, abs=1e-2)


def test_disabled_client_raises_unavailable():
    client = WeStockClient({"enabled": False})
    with pytest.raises(WeStockUnavailableError):
        client.fetch_kline_df("600519")


def test_circuit_breaker_limit():
    client = WeStockClient({"enabled": True, "max_retries": 1, "max_calls_per_run": 1})
    mock_proc = CompletedProcess(args=[], returncode=0, stdout="数据为空", stderr="")
    with patch("backend_core.data_collectors.westock.client.subprocess.run", return_value=mock_proc):
        assert client.fetch_kline_rows("600519") == []
        with pytest.raises(WeStockCircuitOpenError):
            client.fetch_kline_rows("000001")
        client.reset_call_count()
        assert client.fetch_kline_rows("000001") == []


def test_channel_unavailable_fails_fast_without_retry():
    client = WeStockClient({"enabled": True, "max_retries": 3, "retry_delay": 0})
    mock_proc = CompletedProcess(
        args=[],
        returncode=1,
        stdout='命令 "quote" 在当前渠道不可用',
        stderr="",
    )
    with patch(
        "backend_core.data_collectors.westock.client.subprocess.run",
        return_value=mock_proc,
    ) as mock_run:
        with pytest.raises(WeStockUnavailableError):
            client._run_cli(["quote", "sh600519"])
    assert mock_run.call_count == 1


def test_timeout_retries_then_raises():
    client = WeStockClient({"enabled": True, "max_retries": 2, "retry_delay": 0, "timeout": 1})
    with patch(
        "backend_core.data_collectors.westock.client.subprocess.run",
        side_effect=TimeoutExpired(cmd="npx", timeout=1),
    ) as mock_run:
        with pytest.raises(WeStockError):
            client.fetch_kline_rows("600519")
    assert mock_run.call_count == 2


SAMPLE_ASFUND = """
| code | BlockNetFlow | ClosePrice | EndDate | JumboNetFlow | MainInFlow | MainNetFlow | MainNetFlow10D | MainNetFlow20D | MainNetFlow5D | MainOutFlow | MidNetFlow | SmallNetFlow |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| sh600519 | 458871 | 1529.57 | 2026-12-24 | -458871 | 7953764 | 0 | -892004385 | -910080568 | -211700617 | 7953764 | 1530 | -1530 |
""".strip()

SAMPLE_HKFUND = """
| code | AvgDealPrice | ClosePrice | EndDate | MainIn | MainNetFlow | MainOut | RetailIn | RetailNetFlow | RetailOut | TotalNetFlow | _lgtHoldInfo.LgtCapChgDaily | _lgtHoldInfo.LgtHoldRatio | _lgtHoldInfo.LgtHoldShares | _lgtHoldInfo.LgtShareChgDaily |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| hk00700 | 356.911 | 356.80 | 2026-12-24 | 0 | 100 | 0 | 0 | -50 | 0 | 50 | -1425051038.26 | 12.30 | 1118467479.00 | -3952063.00 |

**南下资金持仓**

| LgtCapChgDaily | LgtHoldRatio |
| --- | --- |
| -1425051038.26 | 12.30 |
""".strip()

SAMPLE_MARGIN = """
| code | name | date | FinanceValue | SecurityValue | FinanceBuyValue | FinanceRefundValue | TradingValue | TradingValueDif | FinanceValueDOD | SecurityValueDOD |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| sh600519 | 贵州茅台 | 2026-12-24 | 14318158250.00 | 366034140.00 | 426913130.00 | 564666423.00 | 14684192390.00 | 13952124110.00 | -0.95 | 4.25 |
""".strip()

SAMPLE_ETF_NAV = """
| date | nav | navChange | navChangePct | accNav |
| --- | --- | --- | --- | --- |
| 2026-12-23 | 4.00 | 0 | -0.72 | 0 |
| 2026-12-24 | 4.01 | 0 | 0.07 | 0 |
""".strip()


def test_parse_markdown_table_only_first_table():
    rows = parse_markdown_table(SAMPLE_HKFUND)
    assert len(rows) == 1
    assert rows[0]["code"] == "hk00700"
    assert rows[0]["_lgtHoldInfo.LgtHoldRatio"] == "12.30"


def test_fetch_asfund_df():
    client = WeStockClient({"enabled": True, "max_retries": 1})
    mock_proc = CompletedProcess(args=[], returncode=0, stdout=SAMPLE_ASFUND, stderr="")
    with patch("backend_core.data_collectors.westock.client.subprocess.run", return_value=mock_proc):
        df = client.fetch_asfund_df("600519")
    assert len(df) == 1
    assert df.loc[0, "日期"] == "2026-12-24"
    assert df.loc[0, "超大单净流入-净额"] == -458871.0
    assert df.loc[0, "大单净流入-净额"] == 458871.0
    assert df.loc[0, "source"] == "westock"


def test_fetch_hkfund_df():
    client = WeStockClient({"enabled": True, "max_retries": 1})
    mock_proc = CompletedProcess(args=[], returncode=0, stdout=SAMPLE_HKFUND, stderr="")
    with patch("backend_core.data_collectors.westock.client.subprocess.run", return_value=mock_proc):
        df = client.fetch_hkfund_df("00700")
    assert len(df) == 1
    assert df.loc[0, "code"] == "00700"
    assert df.loc[0, "lgt_hold_ratio"] == 12.30
    assert df.loc[0, "total_net_flow"] == 50.0


def test_fetch_lhb_df_empty():
    client = WeStockClient({"enabled": True, "max_retries": 1})
    mock_proc = CompletedProcess(args=[], returncode=0, stdout="当日无龙虎榜数据", stderr="")
    with patch("backend_core.data_collectors.westock.client.subprocess.run", return_value=mock_proc):
        df = client.fetch_lhb_df("600519")
    assert df.empty


def test_fetch_margintrade_df():
    client = WeStockClient({"enabled": True, "max_retries": 1})
    mock_proc = CompletedProcess(args=[], returncode=0, stdout=SAMPLE_MARGIN, stderr="")
    with patch("backend_core.data_collectors.westock.client.subprocess.run", return_value=mock_proc):
        df = client.fetch_margintrade_df("600519")
    assert len(df) == 1
    assert df.loc[0, "code"] == "600519"
    assert df.loc[0, "rzye"] == 14318158250.0
    assert df.loc[0, "rzrqye"] == 14684192390.0


def test_fetch_etf_nav_df():
    client = WeStockClient({"enabled": True, "max_retries": 1})
    mock_proc = CompletedProcess(args=[], returncode=0, stdout=SAMPLE_ETF_NAV, stderr="")
    with patch("backend_core.data_collectors.westock.client.subprocess.run", return_value=mock_proc):
        df = client.fetch_etf_nav_df("510300", "2026-12-23", "2026-12-24")
    assert list(df["date"]) == ["2026-12-23", "2026-12-24"]
    assert df.loc[1, "nav"] == 4.01
    assert df.loc[1, "navChangePct"] == 0.07
