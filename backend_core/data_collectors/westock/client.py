"""
westock-data-clawhub CLI 兜底数据源客户端。

设计定位：
- 作为现有采集数据源（新浪 / 东财 / 同花顺 / Tushare / AKShare）全部失败时的补充兜底源。
- 实测当前渠道支持 kline、minute、finance、asfund、hkfund、technical、chip 等命令；
  不支持 quote 命令，且逗号批量 kline 实测可能返回空，因此默认按单股调用。
- 默认输出为 Markdown 表格，本模块负责解析并转换为与 akshare 一致的 DataFrame：
  - A 股 kline volume 单位：手（与 ak.stock_zh_a_hist 对齐）
  - 港股 kline volume 单位：股（与 ak.stock_hk_hist 对齐）
"""

from __future__ import annotations

import logging
import shutil
import subprocess
import threading
import time
from typing import Any, Dict, List, Optional

import pandas as pd

from backend_core.config.config import DATA_COLLECTORS

logger = logging.getLogger(__name__)


class WeStockError(RuntimeError):
    """westock-data 调用失败基础异常。"""


class WeStockUnavailableError(WeStockError):
    """westock-data 未启用、CLI 不可用或当前渠道不支持该命令。"""


class WeStockCircuitOpenError(WeStockError):
    """达到单次运行熔断调用上限。"""


def to_westock_symbol(code: str, market: Optional[str] = None) -> str:
    """
    将项目内股票代码转为 westock-data 所需格式：
    - 沪市：sh600519
    - 深市：sz000001
    - 北交所：bj830799
    - 港股：hk00700
    - 美股：usAAPL
    """
    raw = str(code or "").strip()
    if not raw:
        raise ValueError("股票代码为空")

    if "." in raw:
        left, right = raw.split(".", 1)
        raw = left.strip()
        if not market and right.strip():
            market = right.strip().upper()

    low = raw.lower()
    for prefix in ("sh", "sz", "bj", "hk", "us"):
        if low.startswith(prefix) and len(raw) > len(prefix):
            body = raw[len(prefix) :]
            if prefix == "us":
                return f"us{body.upper()}"
            if prefix == "hk":
                return f"hk{body.zfill(5)}"
            return f"{prefix}{body.zfill(6)}"

    mkt = (market or "").strip().upper()
    if mkt == "HK":
        return f"hk{raw.zfill(5)}"
    if mkt == "US":
        return f"us{raw.upper()}"
    if mkt in ("SH", "SZ", "BJ"):
        return f"{mkt.lower()}{raw.zfill(6)}"

    if raw.isdigit():
        if len(raw) == 5:
            return f"hk{raw}"
        c = raw.zfill(6)
        if c.startswith(("6", "9", "5")):
            return f"sh{c}"
        if c.startswith(("4", "8")):
            return f"bj{c}"
        return f"sz{c}"

    return f"us{raw.upper()}"


def parse_markdown_table(text: str) -> List[Dict[str, str]]:
    """
    解析 westock-data CLI 返回的第一张连续 Markdown 表格为字典列表。
    若内容为「数据为空」或无表格，返回空列表。
    （例如 hkfund 会输出两张表，只取第一张避免混入第二张表的表头与数据。）
    """
    if not text:
        return []

    table_lines: List[str] = []
    in_table = False
    for raw_line in text.splitlines():
        line = raw_line.strip()
        is_pipe = bool(line) and line.startswith("|") and line.endswith("|")
        if is_pipe:
            table_lines.append(line)
            in_table = True
        elif in_table:
            break

    if len(table_lines) < 2:
        return []

    def _split_row(row: str) -> List[str]:
        return [cell.strip() for cell in row.strip("|").split("|")]

    headers = _split_row(table_lines[0])
    if not headers:
        return []

    rows: List[Dict[str, str]] = []
    for line in table_lines[1:]:
        cells = _split_row(line)
        # 跳过分隔线（| --- | --- |）
        if all(set(c.replace(":", "").replace("-", "")) == set() for c in cells if c):
            continue
        if len(cells) != len(headers):
            if len(cells) < len(headers):
                cells.extend([""] * (len(headers) - len(cells)))
            else:
                cells = cells[: len(headers)]
        rows.append(dict(zip(headers, cells)))
    return rows


def _to_float(val: Any) -> Optional[float]:
    if val is None:
        return None
    s = str(val).strip()
    if not s or s in ("-", "--", "N/A", "null", "None", "nan"):
        return None
    s = s.replace(",", "").replace("%", "")
    try:
        return float(s)
    except ValueError:
        return None


def _normalize_date_str(val: Any) -> str:
    s = str(val or "").strip()
    if len(s) == 8 and s.isdigit():
        return f"{s[:4]}-{s[4:6]}-{s[6:8]}"
    return s


class WeStockClient:
    """westock-data-clawhub CLI 封装（带超时、重试与单次调用熔断上限）。"""

    def __init__(self, config: Optional[Dict[str, Any]] = None):
        cfg = dict(DATA_COLLECTORS.get("westock", {}))
        if config:
            cfg.update(config)
        self.enabled: bool = bool(cfg.get("enabled", True))
        self.cli_cmd: str = str(cfg.get("cli_cmd") or "westock-data-clawhub").strip()
        self.use_npx: bool = bool(cfg.get("use_npx", True))
        self.timeout: int = int(cfg.get("timeout", 30))
        self.max_retries: int = max(1, int(cfg.get("max_retries", 2)))
        self.retry_delay: float = float(cfg.get("retry_delay", 2))
        self.max_calls_per_run: int = int(cfg.get("max_calls_per_run", 50))
        self._call_count: int = 0
        self._lock = threading.Lock()

    def reset_call_count(self) -> None:
        """重置熔断计数（可供新任务开始时调用）。"""
        with self._lock:
            self._call_count = 0

    @property
    def call_count(self) -> int:
        with self._lock:
            return self._call_count

    def _build_command(self, args: List[str]) -> List[str]:
        direct = shutil.which(self.cli_cmd)
        if direct:
            return [direct, *args]
        if self.use_npx:
            npx_bin = shutil.which("npx") or shutil.which("npx.cmd") or "npx"
            return [npx_bin, "-y", self.cli_cmd, *args]
        raise WeStockUnavailableError(f"未找到 westock CLI 命令: {self.cli_cmd}")

    def _run_cli(self, args: List[str]) -> str:
        if not self.enabled:
            raise WeStockUnavailableError("westock 兜底数据源已禁用（WESTOCK_FALLBACK_ENABLED=false）")

        with self._lock:
            if self.max_calls_per_run > 0 and self._call_count >= self.max_calls_per_run:
                raise WeStockCircuitOpenError(
                    f"westock 单次运行调用次数已达上限 {self.max_calls_per_run}，触发熔断"
                )
            self._call_count += 1

        cmd = self._build_command(args)
        last_err: Optional[str] = None
        for attempt in range(1, self.max_retries + 1):
            try:
                proc = subprocess.run(
                    cmd,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=self.timeout,
                    shell=False,
                )
            except subprocess.TimeoutExpired as exc:
                last_err = f"timeout after {self.timeout}s: {exc}"
                logger.warning("westock CLI 超时 (%d/%d): %s", attempt, self.max_retries, args)
            except FileNotFoundError as exc:
                raise WeStockUnavailableError(f"无法执行 westock CLI ({cmd[0]}): {exc}") from exc
            else:
                stdout = (proc.stdout or "").strip()
                stderr = (proc.stderr or "").strip()
                if proc.returncode == 0:
                    return stdout
                if "在当前渠道不可用" in stdout or "在当前渠道不可用" in stderr:
                    raise WeStockUnavailableError(stdout or stderr)
                last_err = stderr or stdout or f"exit code {proc.returncode}"
                logger.warning(
                    "westock CLI 执行失败 (%d/%d) rc=%s: %s",
                    attempt,
                    self.max_retries,
                    proc.returncode,
                    last_err,
                )

            if attempt < self.max_retries:
                time.sleep(self.retry_delay * attempt)

        raise WeStockError(f"westock CLI 重试 {self.max_retries} 次后失败: {last_err}")

    def fetch_kline_rows(
        self,
        code: str,
        market: Optional[str] = None,
        period: str = "day",
        limit: int = 250,
        fq: Optional[str] = None,
    ) -> List[Dict[str, str]]:
        """调用 westock kline 返回原始字典列表。"""
        symbol = to_westock_symbol(code, market=market)
        args = ["kline", symbol, "--period", period, "--limit", str(max(1, int(limit)))]
        if fq:
            args.extend(["--fq", fq])
        output = self._run_cli(args)
        if not output or "数据为空" in output:
            return []
        return parse_markdown_table(output)

    def fetch_kline_df(
        self,
        code: str,
        market: Optional[str] = None,
        period: str = "day",
        limit: int = 250,
        fq: Optional[str] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
    ) -> pd.DataFrame:
        """
        返回与 ak.stock_zh_a_hist / ak.stock_hk_hist 列名兼容的 DataFrame：
        ['日期', '开盘', '收盘', '最高', '最低', '成交量', '成交额', '换手率', '涨跌额', '涨跌幅', '振幅']

        单位说明（已实测核对）：
        - A 股：成交量单位「手」，成交额单位「元」
        - 港股：成交量单位「股」，成交额单位「港元」
        """
        raw_rows = self.fetch_kline_rows(code, market=market, period=period, limit=limit, fq=fq)
        if not raw_rows:
            return pd.DataFrame()

        records: List[Dict[str, Any]] = []
        for r in raw_rows:
            dt = _normalize_date_str(r.get("date"))
            if not dt:
                continue
            records.append(
                {
                    "日期": dt,
                    "开盘": _to_float(r.get("open")),
                    "收盘": _to_float(r.get("last") if "last" in r else r.get("close")),
                    "最高": _to_float(r.get("high")),
                    "最低": _to_float(r.get("low")),
                    "成交量": _to_float(r.get("volume")),
                    "成交额": _to_float(r.get("amount")),
                    "换手率": _to_float(r.get("exchange")),
                }
            )
        if not records:
            return pd.DataFrame()

        df = pd.DataFrame(records).sort_values("日期", ascending=True).reset_index(drop=True)

        # 基于前收盘价补齐 涨跌额 / 涨跌幅 / 振幅（下游入库直接使用）
        prev_close = df["收盘"].shift(1)
        df["涨跌额"] = (df["收盘"] - prev_close).round(4)
        valid_prev = prev_close.where(prev_close > 0)
        df["涨跌幅"] = ((df["收盘"] - prev_close) / valid_prev * 100).round(2)
        df["振幅"] = ((df["最高"] - df["最低"]) / valid_prev * 100).round(2)

        if start_date:
            s_norm = _normalize_date_str(start_date)
            df = df[df["日期"] >= s_norm]
        if end_date:
            e_norm = _normalize_date_str(end_date)
            df = df[df["日期"] <= e_norm]

        return df.reset_index(drop=True)

    def fetch_asfund_df(
        self,
        code: str,
        date: Optional[str] = None,
    ) -> pd.DataFrame:
        """
        获取 A 股主力资金流向（westock asfund），返回与 stock_fund_flow_em_daily
        解析逻辑兼容的 DataFrame，并标记 source='westock'。
        金额单位：元。
        """
        symbol = to_westock_symbol(code)
        args = ["asfund", symbol]
        if date:
            args.extend(["--date", _normalize_date_str(date)])
        output = self._run_cli(args)
        if not output or "数据为空" in output or "无数据" in output:
            return pd.DataFrame()
        raw_rows = parse_markdown_table(output)
        if not raw_rows:
            return pd.DataFrame()

        records: List[Dict[str, Any]] = []
        for r in raw_rows:
            td = _normalize_date_str(r.get("EndDate") or r.get("date"))
            if not td:
                continue
            records.append(
                {
                    "日期": td,
                    "主力净流入-净额": _to_float(r.get("MainNetFlow")),
                    "超大单净流入-净额": _to_float(r.get("JumboNetFlow")),
                    "大单净流入-净额": _to_float(r.get("BlockNetFlow")),
                    "中单净流入-净额": _to_float(r.get("MidNetFlow")),
                    "小单净流入-净额": _to_float(r.get("SmallNetFlow")),
                    "主力流入": _to_float(r.get("MainInFlow")),
                    "主力流出": _to_float(r.get("MainOutFlow")),
                    "主力净流入-5日": _to_float(r.get("MainNetFlow5D")),
                    "主力净流入-10日": _to_float(r.get("MainNetFlow10D")),
                    "主力净流入-20日": _to_float(r.get("MainNetFlow20D")),
                    "收盘价": _to_float(r.get("ClosePrice")),
                    "source": "westock",
                }
            )
        return pd.DataFrame(records)

    def fetch_hkfund_df(
        self,
        code: str,
        date: Optional[str] = None,
    ) -> pd.DataFrame:
        """
        获取港股资金流向与南向持仓（westock hkfund）。
        返回标准化字段 DataFrame，金额单位：港元。
        """
        symbol = to_westock_symbol(code, market="HK")
        args = ["hkfund", symbol]
        if date:
            args.extend(["--date", _normalize_date_str(date)])
        output = self._run_cli(args)
        if not output or "数据为空" in output or "无数据" in output:
            return pd.DataFrame()
        raw_rows = parse_markdown_table(output)
        if not raw_rows:
            return pd.DataFrame()

        records: List[Dict[str, Any]] = []
        for r in raw_rows:
            td = _normalize_date_str(r.get("EndDate") or r.get("date"))
            if not td:
                continue
            records.append(
                {
                    "trade_date": td,
                    "code": str(code).strip().lower().removeprefix("hk").zfill(5),
                    "close_price": _to_float(r.get("ClosePrice")),
                    "avg_deal_price": _to_float(r.get("AvgDealPrice")),
                    "main_in": _to_float(r.get("MainIn")),
                    "main_out": _to_float(r.get("MainOut")),
                    "main_net_flow": _to_float(r.get("MainNetFlow")),
                    "retail_in": _to_float(r.get("RetailIn")),
                    "retail_out": _to_float(r.get("RetailOut")),
                    "retail_net_flow": _to_float(r.get("RetailNetFlow")),
                    "total_net_flow": _to_float(r.get("TotalNetFlow")),
                    "lgt_hold_ratio": _to_float(r.get("_lgtHoldInfo.LgtHoldRatio")),
                    "lgt_hold_shares": _to_float(r.get("_lgtHoldInfo.LgtHoldShares")),
                    "lgt_cap_chg_daily": _to_float(r.get("_lgtHoldInfo.LgtCapChgDaily")),
                    "lgt_share_chg_daily": _to_float(r.get("_lgtHoldInfo.LgtShareChgDaily")),
                    "source": "westock",
                }
            )
        return pd.DataFrame(records)

    def fetch_lhb_df(
        self,
        code: str,
        date: Optional[str] = None,
    ) -> pd.DataFrame:
        """
        获取 A 股龙虎榜（westock lhb）。无上榜数据时返回空 DataFrame。
        """
        symbol = to_westock_symbol(code)
        args = ["lhb", symbol]
        if date:
            args.extend(["--date", _normalize_date_str(date)])
        output = self._run_cli(args)
        if not output or "无龙虎榜" in output or "数据为空" in output:
            return pd.DataFrame()
        raw_rows = parse_markdown_table(output)
        if not raw_rows:
            return pd.DataFrame()
        df = pd.DataFrame(raw_rows)
        df["source"] = "westock"
        return df

    def fetch_margintrade_df(
        self,
        code: str,
        date: Optional[str] = None,
    ) -> pd.DataFrame:
        """
        获取 A 股单票融资融券明细（westock margintrade），
        列名与 stock_margin_daily / rows_from_margin_df 对齐，单位：元。
        """
        symbol = to_westock_symbol(code)
        args = ["margintrade", symbol]
        if date:
            args.extend(["--date", _normalize_date_str(date)])
        output = self._run_cli(args)
        if not output or "数据为空" in output or "无数据" in output:
            return pd.DataFrame()
        raw_rows = parse_markdown_table(output)
        if not raw_rows:
            return pd.DataFrame()

        records: List[Dict[str, Any]] = []
        for r in raw_rows:
            td = _normalize_date_str(r.get("date"))
            if not td:
                continue
            raw_code = str(r.get("code") or code).strip()
            low_code = raw_code.lower()
            for prefix in ("sh", "sz", "bj"):
                if low_code.startswith(prefix):
                    raw_code = raw_code[len(prefix) :]
                    break
            records.append(
                {
                    "trade_date": td,
                    "code": raw_code.zfill(6) if raw_code.isdigit() else raw_code,
                    "name": (r.get("name") or "").strip() or None,
                    "rzye": _to_float(r.get("FinanceValue")),
                    "rqye": _to_float(r.get("SecurityValue")),
                    "rzmre": _to_float(r.get("FinanceBuyValue")),
                    "rzche": _to_float(r.get("FinanceRefundValue")),
                    "rzrqye": _to_float(r.get("TradingValue")),
                    "rzrq_dif": _to_float(r.get("TradingValueDif")),
                    "rzye_dod_pct": _to_float(r.get("FinanceValueDOD")),
                    "rqye_dod_pct": _to_float(r.get("SecurityValueDOD")),
                }
            )
        return pd.DataFrame(records)

    def fetch_etf_nav_df(
        self,
        code: str,
        start_date: str,
        end_date: str,
    ) -> pd.DataFrame:
        """
        获取 ETF 历史净值（westock etf-nav）。
        返回列：date, nav, navChange, navChangePct, accNav。
        """
        symbol = to_westock_symbol(code)
        s_norm = _normalize_date_str(start_date)
        e_norm = _normalize_date_str(end_date)
        args = ["etf-nav", symbol, "--start", s_norm, "--end", e_norm]
        output = self._run_cli(args)
        if not output or "数据为空" in output or "无数据" in output:
            return pd.DataFrame()
        raw_rows = parse_markdown_table(output)
        if not raw_rows:
            return pd.DataFrame()

        records: List[Dict[str, Any]] = []
        for r in raw_rows:
            td = _normalize_date_str(r.get("date"))
            if not td:
                continue
            records.append(
                {
                    "date": td,
                    "nav": _to_float(r.get("nav")),
                    "navChange": _to_float(r.get("navChange")),
                    "navChangePct": _to_float(r.get("navChangePct")),
                    "accNav": _to_float(r.get("accNav")),
                }
            )
        if not records:
            return pd.DataFrame()
        return pd.DataFrame(records).sort_values("date", ascending=True).reset_index(drop=True)


_default_client: Optional[WeStockClient] = None
_default_lock = threading.Lock()


def get_default_westock_client() -> WeStockClient:
    """获取进程级共享 WeStockClient 实例。"""
    global _default_client
    with _default_lock:
        if _default_client is None:
            _default_client = WeStockClient()
        return _default_client
