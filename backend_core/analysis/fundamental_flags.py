# -*- coding: utf-8 -*-
"""基本面与公告风险排雷标签（只读本地库，失败优雅降级）。"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from sqlalchemy import text
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

_HIGH_RISK_KEYWORDS = (
    "立案",
    "退市",
    "警示",
    "处罚",
    "违约",
    "冻结",
    "失信",
    "破产",
    "停牌核查",
    "终止上市",
    "无法表示意见",
    "否定意见",
    "非标",
    "资金占用",
    "违规担保",
    "面值退市",
    "退市风险",
)

_MEDIUM_RISK_KEYWORDS = (
    "减持",
    "清仓",
    "问询",
    "预亏",
    "亏损",
    "下滑",
    "质押",
    "诉讼",
    "仲裁",
    "担保",
    "监管函",
    "关注函",
    "业绩快报修正",
    "保留意见",
    "会计师事务所",
    "变更审计",
    "更换审计",
    "解聘",
    "高管离职",
    "董事离职",
    "监事离职",
    "内控",
    "跨界",
    "更名",
)


def _f(v: Any) -> Optional[float]:
    try:
        if v is None or v == "":
            return None
        x = float(v)
        return x if x == x else None
    except (TypeError, ValueError):
        return None


def scan_notice_risks(notices: List[Dict[str, Any]]) -> List[Dict[str, str]]:
    """按标题关键词扫描近期公告风险（纯函数，便于单测）。"""
    risks: List[Dict[str, str]] = []
    seen = set()
    for row in notices or []:
        title = str(row.get("notice_title") or row.get("title") or "").strip()
        if not title or title in seen:
            continue
        pdate = str(row.get("publish_date") or "")[:10]
        matched_high = [kw for kw in _HIGH_RISK_KEYWORDS if kw in title]
        if matched_high:
            seen.add(title)
            risks.append(
                {
                    "severity": "high",
                    "keyword": matched_high[0],
                    "title": title,
                    "publish_date": pdate,
                }
            )
            continue
        matched_mid = [kw for kw in _MEDIUM_RISK_KEYWORDS if kw in title]
        if matched_mid:
            seen.add(title)
            risks.append(
                {
                    "severity": "medium",
                    "keyword": matched_mid[0],
                    "title": title,
                    "publish_date": pdate,
                }
            )
    return risks[:6]


def evaluate_fundamental_flags(
    *,
    name: str = "",
    fina: Optional[Dict[str, Any]] = None,
    notice_risks: Optional[List[Dict[str, str]]] = None,
) -> Dict[str, Any]:
    """根据名称/财务/公告生成结构化排雷标签（纯函数，便于单测）。"""
    flags: List[Dict[str, str]] = []
    name_u = str(name or "").upper()
    if "ST" in name_u or "退" in name_u:
        flags.append(
            {
                "code": "st_or_delist",
                "severity": "high",
                "label": f"ST/退市风险股（{name}）",
            }
        )

    fina_summary: Dict[str, Any] = {}
    if isinstance(fina, dict) and fina:
        end_date = str(fina.get("end_date") or "")
        q_sales_yoy = _f(fina.get("q_sales_yoy"))
        q_profit_yoy = _f(fina.get("q_netprofit_yoy"))
        if q_profit_yoy is None:
            q_profit_yoy = _f(fina.get("q_profit_yoy"))
        eps_yoy = _f(fina.get("basic_eps_yoy"))
        roe = _f(fina.get("roe"))
        if roe is None:
            roe = _f(fina.get("roe_waa"))
        fina_summary = {
            "end_date": end_date or None,
            "q_sales_yoy": round(q_sales_yoy, 2) if q_sales_yoy is not None else None,
            "q_profit_yoy": round(q_profit_yoy, 2) if q_profit_yoy is not None else None,
            "basic_eps_yoy": round(eps_yoy, 2) if eps_yoy is not None else None,
            "roe": round(roe, 2) if roe is not None else None,
        }
        if q_profit_yoy is not None and q_profit_yoy <= -30.0:
            flags.append(
                {
                    "code": "profit_drop",
                    "severity": "high" if q_profit_yoy <= -50.0 else "medium",
                    "label": f"单季净利大幅下滑（{q_profit_yoy:.1f}%）",
                }
            )
        elif q_profit_yoy is not None and q_profit_yoy >= 25.0:
            flags.append(
                {
                    "code": "profit_growth",
                    "severity": "positive",
                    "label": f"单季净利高增（+{q_profit_yoy:.1f}%）",
                }
            )
        if q_sales_yoy is not None and q_sales_yoy <= -20.0:
            flags.append(
                {
                    "code": "sales_drop",
                    "severity": "medium",
                    "label": f"单季营收下滑（{q_sales_yoy:.1f}%）",
                }
            )
        if roe is not None and roe < 0:
            flags.append(
                {
                    "code": "negative_roe",
                    "severity": "medium",
                    "label": f"ROE 为负（{roe:.1f}%）",
                }
            )
        elif roe is not None and roe >= 15.0:
            flags.append(
                {
                    "code": "high_roe",
                    "severity": "positive",
                    "label": f"ROE 较高（{roe:.1f}%）",
                }
            )

    nr = list(notice_risks or [])
    for item in nr:
        if item.get("severity") == "high":
            flags.append(
                {
                    "code": "notice_high_risk",
                    "severity": "high",
                    "label": f"重大风险公告（{item.get('keyword')}）：{str(item.get('title') or '')[:32]}",
                }
            )
        elif item.get("severity") == "medium":
            flags.append(
                {
                    "code": "notice_medium_risk",
                    "severity": "medium",
                    "label": f"关注公告（{item.get('keyword')}）：{str(item.get('title') or '')[:32]}",
                }
            )

    high_count = sum(1 for f in flags if f.get("severity") == "high")
    mid_count = sum(1 for f in flags if f.get("severity") == "medium")
    pos_count = sum(1 for f in flags if f.get("severity") == "positive")
    if high_count > 0:
        risk_level, risk_label = "high", "高风险"
    elif mid_count > 0:
        risk_level, risk_label = "medium", "中度关注"
    elif pos_count > 0:
        risk_level, risk_label = "low", "基本面偏正面"
    else:
        risk_level, risk_label = "neutral", "暂无显著风险"

    return {
        "risk_level": risk_level,
        "risk_label": risk_label,
        "high_risk_count": high_count,
        "medium_risk_count": mid_count,
        "positive_count": pos_count,
        "flags": flags,
        "fina": fina_summary or None,
        "notice_risks": nr,
    }


def compute_fundamental_flags(
    db: Session,
    *,
    code: str,
    name: str = "",
    market: str = "CN",
    asof: Optional[str] = None,
    notice_days: int = 30,
) -> Dict[str, Any]:
    """查询财务指标与近期公告，输出排雷标签。"""
    code_n = str(code or "").strip()
    is_hk = (market or "CN").upper() == "HK"
    fina_row: Optional[Dict[str, Any]] = None
    notice_rows: List[Dict[str, Any]] = []

    if not is_hk:
        try:
            row = db.execute(
                text(
                    """
                    SELECT end_date, ann_date, eps, q_eps, basic_eps_yoy,
                           q_eps_yoy, q_profit_yoy, q_netprofit_yoy,
                           q_sales_yoy, roe, roe_waa
                    FROM stock_fina_indicator
                    WHERE code = :code
                    ORDER BY end_date DESC
                    LIMIT 1
                    """
                ),
                {"code": code_n},
            ).mappings().first()
            if row:
                fina_row = dict(row)
        except Exception as e:
            logger.debug("fundamental_flags fina query failed: %s", e)
            try:
                db.rollback()
            except Exception:
                pass

    try:
        ref_dt = datetime.now()
        if asof:
            try:
                ref_dt = datetime.strptime(str(asof)[:10], "%Y-%m-%d")
            except ValueError:
                pass
        since = (ref_dt - timedelta(days=max(7, int(notice_days)))).strftime("%Y-%m-%d")
        rows = db.execute(
            text(
                """
                SELECT notice_title, notice_type, publish_date
                FROM stock_notice_report
                WHERE code = :code
                  AND publish_date >= :since
                ORDER BY publish_date DESC
                LIMIT 40
                """
            ),
            {"code": code_n, "since": since},
        ).mappings().all()
        notice_rows = [dict(r) for r in rows or []]
    except Exception as e:
        logger.debug("fundamental_flags notice query failed: %s", e)
        try:
            db.rollback()
        except Exception:
            pass

    risks = scan_notice_risks(notice_rows)
    data = evaluate_fundamental_flags(name=name, fina=fina_row, notice_risks=risks)
    ok = bool(fina_row is not None or notice_rows or data.get("high_risk_count", 0) > 0)
    return {
        "ok": ok,
        "data": data,
        "error": None if ok else "暂无财务/公告排雷数据",
    }
