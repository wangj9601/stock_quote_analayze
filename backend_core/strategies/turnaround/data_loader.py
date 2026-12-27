# -*- coding: utf-8 -*-
"""困境反转独立策略：只读本地 PostgreSQL 数据加载层。

不依赖其他策略包（SMC / CSB / URT / DBLB），自带轻量点时前复权。
只读查询本地表：
- `historical_quotes`
- `stock_adj_factor`
- `stock_fina_indicator`
- `stock_notice_report`
- `stock_basic_info`
"""

from __future__ import annotations

import bisect
import logging
from datetime import date, timedelta
from typing import Any, Dict, List, Optional, Sequence, Tuple

from sqlalchemy import bindparam, text
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)


from backend_core.analysis.fundamental_flags import cn_board_segment_of as _shared_cn_board_segment_of
from backend_core.analysis.trash_stock_filter import _MAJOR_NOTICE_SQL_PATTERNS, _visibility_sql


def norm_stock_code(code: Any) -> str:
    s = str(code or "").strip()
    if s.isdigit() and len(s) <= 6:
        return s.zfill(6)
    return s


def cn_board_segment_of(code: str) -> str:
    """A 股板块归类：MAIN / CYB / SZ_SME / KCB / BJ（补齐创业板 302 前缀）。"""
    return _shared_cn_board_segment_of(code)


def filter_codes_by_cn_segments(
    codes: Sequence[str],
    cn_board_segments: Optional[Sequence[str]],
) -> List[str]:
    segs = {str(s).strip().upper() for s in (cn_board_segments or []) if str(s).strip()}
    if not segs or "ALL" in segs:
        return list(codes)
    return [c for c in codes if cn_board_segment_of(c) in segs]


def _apply_local_qfq(
    bars: List[Dict[str, Any]],
    factors: Optional[List[Tuple[str, float]]],
) -> List[Dict[str, Any]]:
    """按最新交易日复权因子做轻量前复权（无因子时原样返回）。"""
    if not bars or not factors:
        return bars
    f_dates = [d for d, _ in factors]
    f_vals = [v for _, v in factors]
    asof_date = str(bars[-1]["date"])[:10]
    pos_asof = bisect.bisect_right(f_dates, asof_date) - 1
    if pos_asof < 0 or f_vals[pos_asof] <= 0:
        return bars
    latest_factor = f_vals[pos_asof]

    out: List[Dict[str, Any]] = []
    for b in bars:
        bd = str(b["date"])[:10]
        pos = bisect.bisect_right(f_dates, bd) - 1
        if pos < 0 or f_vals[pos] <= 0:
            ratio = 1.0
        else:
            ratio = f_vals[pos] / latest_factor
        out.append(
            {
                **b,
                "open": float(b["open"]) * ratio,
                "high": float(b["high"]) * ratio,
                "low": float(b["low"]) * ratio,
                "close": float(b["close"]) * ratio,
            }
        )
    return out


class TurnaroundDataLoader:
    """只读本地库加载器（绝不触发外网请求）。"""

    def latest_trade_date(self, db: Session) -> Optional[str]:
        row = db.execute(text("SELECT MAX(date) FROM historical_quotes")).scalar()
        return str(row)[:10] if row else None

    def list_universe(
        self,
        db: Session,
        *,
        asof_date: str,
        stock_codes: Optional[Sequence[str]] = None,
        cn_board_segments: Optional[Sequence[str]] = None,
        exclude_st: bool = True,
    ) -> List[Dict[str, str]]:
        """返回候选股票基础列表（code, name, industry）。"""
        if stock_codes:
            normed = [norm_stock_code(c) for c in stock_codes if str(c).strip()]
            stmt = text(
                """
                SELECT code, COALESCE(name, '') AS name, COALESCE(industry, '') AS industry
                FROM stock_basic_info
                WHERE code IN :codes
                ORDER BY code
                """
            ).bindparams(bindparam("codes", expanding=True))
            rows = db.execute(stmt, {"codes": normed}).mappings().all()
            found = {norm_stock_code(r["code"]): dict(r) for r in rows}
            out = [
                found.get(c, {"code": c, "name": "", "industry": ""})
                for c in normed
            ]
        else:
            # 以最近 10 个自然日内有成交的股票为准，剔除长期停牌或已退市股票
            since = (date.fromisoformat(asof_date[:10]) - timedelta(days=10)).isoformat()
            rows = db.execute(
                text(
                    """
                    SELECT DISTINCT q.code,
                           COALESCE(b.name, q.name, '') AS name,
                           COALESCE(b.industry, '') AS industry
                    FROM historical_quotes q
                    LEFT JOIN stock_basic_info b ON b.code = q.code
                    WHERE q.date >= :since AND q.date <= :asof
                    ORDER BY q.code
                    """
                ),
                {"since": since, "asof": asof_date[:10]},
            ).mappings().all()
            out = [{"code": norm_stock_code(r["code"]), "name": str(r["name"] or ""), "industry": str(r["industry"] or "")} for r in rows]

        allowed_codes = set(filter_codes_by_cn_segments([x["code"] for x in out], cn_board_segments))
        out = [x for x in out if x["code"] in allowed_codes]
        if exclude_st:
            out = [
                x for x in out
                if ("ST" not in x["name"].upper()) and ("退" not in x["name"])
            ]
        return out

    def preload_bars(
        self,
        db: Session,
        *,
        codes: Sequence[str],
        asof_date: str,
        calendar_lookback_days: int = 480,
    ) -> Dict[str, List[Dict[str, Any]]]:
        """批量加载日线 K 线并应用轻量前复权。"""
        if not codes:
            return {}
        min_date = (date.fromisoformat(asof_date[:10]) - timedelta(days=int(calendar_lookback_days))).isoformat()
        stmt = text(
            """
            SELECT code, date, open, high, low, close, volume, amount
            FROM historical_quotes
            WHERE code IN :codes
              AND date >= :min_date
              AND date <= :asof_date
            ORDER BY code, date ASC
            """
        ).bindparams(bindparam("codes", expanding=True))
        rows = db.execute(
            stmt,
            {"codes": list(codes), "min_date": min_date, "asof_date": asof_date[:10]},
        ).mappings().all()

        by_code: Dict[str, List[Dict[str, Any]]] = {}
        for r in rows:
            if r["open"] is None or r["high"] is None or r["low"] is None or r["close"] is None:
                continue
            code = norm_stock_code(r["code"])
            by_code.setdefault(code, []).append(
                {
                    "date": str(r["date"])[:10],
                    "open": float(r["open"]),
                    "high": float(r["high"]),
                    "low": float(r["low"]),
                    "close": float(r["close"]),
                    "volume": float(r["volume"] or 0.0),
                    "amount": float(r["amount"] or 0.0) if r["amount"] is not None else None,
                }
            )

        # 加载复权因子（表不存在或查询异常时优雅降级为不复权）
        factors_by_code: Dict[str, List[Tuple[str, float]]] = {}
        try:
            f_stmt = text(
                """
                SELECT code, trade_date, adj_factor
                FROM stock_adj_factor
                WHERE code IN :codes
                  AND trade_date <= :asof_date
                ORDER BY code, trade_date ASC
                """
            ).bindparams(bindparam("codes", expanding=True))
            f_rows = db.execute(f_stmt, {"codes": list(codes), "asof_date": asof_date[:10]}).mappings().all()
            for r in f_rows:
                val = float(r["adj_factor"] or 0.0)
                if val > 0:
                    factors_by_code.setdefault(norm_stock_code(r["code"]), []).append(
                        (str(r["trade_date"])[:10], val)
                    )
        except Exception as e:
            logger.debug("turnaround adj_factor load skipped: %s", e)
            try:
                db.rollback()
            except Exception:
                pass

        for code in list(by_code.keys()):
            by_code[code] = _apply_local_qfq(by_code[code], factors_by_code.get(code))
        return by_code

    def preload_fina_history(
        self,
        db: Session,
        *,
        codes: Sequence[str],
        asof_date: str,
        periods: int = 4,
    ) -> Dict[str, List[Dict[str, Any]]]:
        """批量加载多期 `stock_fina_indicator`（按法定可见日 <= asof_date 截断，倒序）。"""
        if not codes:
            return {}
        asof_compact = asof_date[:10].replace("-", "")
        vis_sql = _visibility_sql("end_date", "ann_date")
        result: Dict[str, List[Dict[str, Any]]] = {}
        try:
            stmt = text(
                f"""
                SELECT code, end_date, ann_date, eps, q_eps, basic_eps_yoy,
                       q_eps_yoy, q_profit_yoy, q_netprofit_yoy,
                       q_sales_yoy, roe, roe_waa
                FROM stock_fina_indicator
                WHERE code IN :codes
                  AND ({vis_sql}) <= :asof_compact
                ORDER BY code, end_date DESC
                """
            ).bindparams(bindparam("codes", expanding=True))
            rows = db.execute(stmt, {"codes": list(codes), "asof_compact": asof_compact}).mappings().all()
            for r in rows:
                c = norm_stock_code(r["code"])
                bucket = result.setdefault(c, [])
                if len(bucket) < periods:
                    bucket.append(dict(r))
        except Exception as e:
            logger.debug("turnaround fina load skipped: %s", e)
            try:
                db.rollback()
            except Exception:
                pass
        return result

    def preload_notices(
        self,
        db: Session,
        *,
        codes: Sequence[str],
        asof_date: str,
        lookback_days: int = 180,
        major_lookback_days: int = 365,
    ) -> Dict[str, List[Dict[str, Any]]]:
        """双窗口批量加载公告（365天重大治理先筛选 + 180天常规窗口，严格 <= asof_date）。"""
        if not codes:
            return {}
        asof_iso = asof_date[:10]
        asof_dt = date.fromisoformat(asof_iso)
        since_reg = (asof_dt - timedelta(days=int(lookback_days))).isoformat()
        since_major = (asof_dt - timedelta(days=max(int(lookback_days), int(major_lookback_days)))).isoformat()
        major_like_clause = " OR ".join(f"notice_title LIKE :mp{i}" for i in range(len(_MAJOR_NOTICE_SQL_PATTERNS)))
        major_like_params = {f"mp{i}": pat for i, pat in enumerate(_MAJOR_NOTICE_SQL_PATTERNS)}
        result: Dict[str, List[Dict[str, Any]]] = {}
        try:
            major_stmt = text(
                f"""
                SELECT code, notice_title, notice_type, publish_date
                FROM stock_notice_report
                WHERE code IN :codes
                  AND SUBSTRING(CAST(publish_date AS TEXT), 1, 10) >= :since_major
                  AND SUBSTRING(CAST(publish_date AS TEXT), 1, 10) <= :asof_date
                  AND ({major_like_clause})
                ORDER BY code, publish_date DESC
                """
            ).bindparams(bindparam("codes", expanding=True))
            major_rows = db.execute(
                major_stmt,
                {
                    "codes": list(codes),
                    "since_major": since_major,
                    "asof_date": asof_iso,
                    **major_like_params,
                },
            ).mappings().all()
            seen_per_code: Dict[str, set] = {}
            for r in major_rows:
                c = norm_stock_code(r["code"])
                bucket = result.setdefault(c, [])
                seen = seen_per_code.setdefault(c, set())
                t = str(r.get("notice_title") or "").strip()
                if len(bucket) < 20 and t and t not in seen:
                    seen.add(t)
                    bucket.append(dict(r))

            reg_stmt = text(
                """
                SELECT code, notice_title, notice_type, publish_date
                FROM stock_notice_report
                WHERE code IN :codes
                  AND SUBSTRING(CAST(publish_date AS TEXT), 1, 10) >= :since
                  AND SUBSTRING(CAST(publish_date AS TEXT), 1, 10) <= :asof_date
                ORDER BY code, publish_date DESC
                """
            ).bindparams(bindparam("codes", expanding=True))
            reg_rows = db.execute(
                reg_stmt,
                {"codes": list(codes), "since": since_reg, "asof_date": asof_iso},
            ).mappings().all()
            for r in reg_rows:
                c = norm_stock_code(r["code"])
                bucket = result.setdefault(c, [])
                seen = seen_per_code.setdefault(c, set())
                t = str(r.get("notice_title") or "").strip()
                if len(bucket) < 60 and t and t not in seen:
                    seen.add(t)
                    bucket.append(dict(r))
        except Exception as e:
            logger.debug("turnaround notice load skipped: %s", e)
            try:
                db.rollback()
            except Exception:
                pass
        return result

    def preload_financial_risk_metrics(
        self,
        db: Session,
        *,
        codes: Sequence[str],
        asof_date: str,
        periods: int = 4,
    ) -> Dict[str, Dict[str, Any]]:
        """批量加载 `stock_financial_risk_snapshot`（按法定可见日 <= asof_date 截断，且保证 4 期年报）。"""
        if not codes:
            return {}
        asof_compact = asof_date[:10].replace("-", "")
        vis_sql = _visibility_sql("report_date", "ann_date")
        grouped: Dict[str, List[Dict[str, Any]]] = {}
        try:
            stmt = text(
                f"""
                SELECT code, report_date, ann_date, report_type,
                       total_revenue, revenue, deducted_revenue,
                       operating_cost, gross_margin_pct,
                       operating_cash_flow, total_assets, total_liabilities,
                       net_assets, debt_to_asset_ratio,
                       monetary_funds, short_term_debt,
                       goodwill, goodwill_to_net_assets_ratio,
                       pledge_ratio, audit_opinion, is_non_standard_audit
                FROM stock_financial_risk_snapshot
                WHERE code IN :codes
                  AND ({vis_sql}) <= :asof_compact
                ORDER BY code, report_date DESC
                """
            ).bindparams(bindparam("codes", expanding=True))
            rows = db.execute(stmt, {"codes": list(codes), "asof_compact": asof_compact}).mappings().all()
            for r in rows:
                c = norm_stock_code(r["code"])
                bucket = grouped.setdefault(c, [])
                if len(bucket) < max(12, periods * 3):
                    bucket.append(dict(r))
        except Exception as e:
            logger.debug("turnaround financial risk snapshot load skipped: %s", e)
            try:
                db.rollback()
            except Exception:
                pass
            return {}

        out: Dict[str, Dict[str, Any]] = {}
        for code, hist in grouped.items():
            if not hist:
                continue
            latest = hist[0]
            annual_rows = [x for x in hist if str(x.get("report_date") or "")[4:8] == "1231"]
            latest_annual = annual_rows[0] if annual_rows else None

            # 毛利率倒序序列（优先同口径计算）
            gms: List[float] = []
            for x in hist:
                gm = x.get("gross_margin_pct")
                if gm is None and x.get("revenue") and x.get("operating_cost") is not None:
                    rev = float(x["revenue"])
                    cost = float(x["operating_cost"])
                    if rev > 0 and cost >= 0:
                        gm = round((rev - cost) / rev * 100.0, 2)
                if gm is not None:
                    gms.append(round(float(gm), 2))
                if len(gms) >= periods:
                    break

            # 连续经营性现金流为负年数（按年报统计）
            neg_ocf_years = 0
            for ar in annual_rows:
                ocf_v = ar.get("operating_cash_flow")
                if ocf_v is not None and float(ocf_v) < 0:
                    neg_ocf_years += 1
                else:
                    break

            ta = latest.get("total_assets")
            mf = latest.get("monetary_funds")
            sd = latest.get("short_term_debt")
            cash_to_assets = (float(mf) / float(ta)) if (ta and float(ta) > 0 and mf is not None) else None
            debt_to_assets = (float(sd) / float(ta)) if (ta and float(ta) > 0 and sd is not None) else None

            # 营收规模优先取最新年报扣除后营收/营业收入（避免季报误触发年营收退市红线）
            rev_source = latest_annual or latest
            ded_rev = rev_source.get("deducted_revenue") if latest_annual else None
            ann_rev = rev_source.get("revenue") if latest_annual else None
            if ann_rev is None and latest_annual:
                ann_rev = rev_source.get("total_revenue")

            ocf_val = (
                latest_annual.get("operating_cash_flow")
                if latest_annual and latest_annual.get("operating_cash_flow") is not None
                else latest.get("operating_cash_flow")
            )

            out[code] = {
                "report_date": latest.get("report_date"),
                "annual_report_date": latest_annual.get("report_date") if latest_annual else None,
                "deducted_revenue_yuan": float(ded_rev) if ded_rev is not None else None,
                "annual_revenue_yuan": float(ann_rev) if ann_rev is not None else None,
                "gross_margins": gms or None,
                "operating_cash_flow": float(ocf_val) if ocf_val is not None else None,
                "negative_ocf_years": neg_ocf_years if annual_rows else None,
                "debt_ratio_pct": float(latest["debt_to_asset_ratio"]) if latest.get("debt_to_asset_ratio") is not None else None,
                "cash_to_assets": round(cash_to_assets, 4) if cash_to_assets is not None else None,
                "interest_debt_to_assets": round(debt_to_assets, 4) if debt_to_assets is not None else None,
                "goodwill_to_equity_pct": (
                    float(latest["goodwill_to_net_assets_ratio"])
                    if latest.get("goodwill_to_net_assets_ratio") is not None
                    else None
                ),
                "pledge_ratio_pct": float(latest["pledge_ratio"]) if latest.get("pledge_ratio") is not None else None,
                "audit_opinion": latest.get("audit_opinion"),
                "is_non_standard_audit": bool(latest.get("is_non_standard_audit")),
            }
        return out
