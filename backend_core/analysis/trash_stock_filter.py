# -*- coding: utf-8 -*-
"""A 股垃圾股排雷过滤引擎（统一打标提示 + 可选硬过滤剔除）。

覆盖四个维度：
1. 最硬核退市红线：ST/*ST/退市整理、连续20日低于1元（面值退市）、
   年报亏损+营收低于3亿元、净资产为负、非标审计意见。
2. 财务报表排雷：近3年扣非净利润连亏、经营现金流连负、存贷双高、
   非金融类资产负债率>80%、商誉占净资产>30%、大股东高质押。
3. 公司治理与监管：立案/退市/处罚/违约/资金占用/违规担保等重大公告；
   11月~次年4月年报披露窗口内突然变更/解聘会计师事务所加重风险。
4. 交易与盘面特征：股价低于2元且营收逼近3亿元、低价低市值提示等。

设计原则：
- 纯函数 `evaluate_trash_stock_risk` 与 DB 批量加载 `load_trash_filter_context` 分离，便于单测与复用。
- 支持 `mode="hard"`（硬过滤剔除高危标的，同时给保留标的打风险标签）与
  `mode="shadow"`（仅打标提示，不剔除）。
- 表缺失或部分字段缺失时优雅降级，绝不中断选股主流程。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from sqlalchemy import text
from sqlalchemy.orm import Session

from backend_core.analysis.fundamental_flags import scan_notice_risks

logger = logging.getLogger(__name__)

_FINANCIAL_INDUSTRY_KEYWORDS = (
    "银行",
    "证券",
    "保险",
    "金融",
    "信托",
    "期货",
    "租赁",
    "多元金融",
)

_AUDIT_CHANGE_KEYWORDS = (
    "会计师事务所",
    "变更审计",
    "更换审计",
    "改聘",
    "解聘会计师",
    "解聘",
)

_NON_STANDARD_AUDIT_KEYWORDS = (
    "无法表示意见",
    "否定意见",
    "保留意见",
    "非标",
)


def _is_non_standard_opinion(opinion: str) -> bool:
    """判定审计意见是否为非标意见（注意排除「标准无保留意见」/「无保留意见」）。"""
    op = str(opinion or "").strip()
    if not op:
        return False
    if "标准无保留" in op:
        return False
    if "无保留意见" in op and "强调事项" not in op and "持续经营" not in op and "保留意见" not in op.replace("无保留意见", ""):
        return False
    if "无保留意见" in op:
        cleaned = op.replace("无保留意见", "")
        return any(kw in cleaned for kw in _NON_STANDARD_AUDIT_KEYWORDS)
    return any(kw in op for kw in _NON_STANDARD_AUDIT_KEYWORDS)


@dataclass
class TrashStockFilterConfig:
    """垃圾股排雷过滤阈值配置。"""

    exclude_st: bool = True
    delist_price_line: float = 1.0
    min_consecutive_below_1_days: int = 20
    low_price_warn_line: float = 2.0
    min_revenue_yuan: float = 3e8  # 主板营收退市红线：3亿元
    near_revenue_line_yuan: float = 3.5e8  # 逼近 3 亿元预警线
    max_debt_ratio: float = 80.0  # 非金融类资产负债率上限（%）
    max_goodwill_ratio: float = 30.0  # 商誉占净资产比例上限（%）
    consecutive_loss_years: int = 3  # 近 3 年扣非净利润连亏
    consecutive_neg_ocf_years: int = 2  # 连续经营现金流为负年数预警
    max_pledge_ratio_warn: float = 70.0  # 大股东高质押预警（%）
    max_pledge_ratio_block: float = 80.0  # 极高质押硬过滤（%）
    cash_to_assets_high_pct: float = 20.0  # 存贷双高：货币资金/总资产 >= 20%
    short_debt_to_cash_high_pct: float = 50.0  # 存贷双高：短期借款/货币资金 >= 50%
    notice_days: int = 90
    exclude_high_risk_notice: bool = True
    hard_block_on_non_standard_audit: bool = True
    hard_block_on_negative_net_assets: bool = True
    hard_block_on_revenue_profit_redline: bool = True
    hard_block_on_debt_ratio: bool = True
    hard_block_on_goodwill_ratio: bool = True
    hard_block_on_3y_deducted_loss: bool = True
    hard_block_on_low_price_near_rev: bool = True
    hard_block_on_par_value_delist: bool = True
    hard_block_on_extreme_pledge: bool = False  # 默认预警，可按需改为硬过滤
    skip_debt_ratio_for_financials: bool = True
    extra_high_risk_keywords: Tuple[str, ...] = field(default_factory=tuple)


def _f(v: Any) -> Optional[float]:
    try:
        if v is None or v == "":
            return None
        x = float(v)
        return x if x == x else None
    except (TypeError, ValueError):
        return None


def is_cn_a_share_code(code: Any) -> bool:
    """是否为 6 位数字 A 股代码（排除 5 位港股等）。"""
    c = str(code or "").strip()
    return len(c) == 6 and c.isdigit()


def is_financial_industry(industry: Optional[str]) -> bool:
    s = str(industry or "").strip()
    if not s:
        return False
    return any(kw in s for kw in _FINANCIAL_INDUSTRY_KEYWORDS)


def _is_annual_report(row: Dict[str, Any]) -> bool:
    rt = str(row.get("report_type") or "").strip().lower()
    if rt == "annual":
        return True
    rd = str(row.get("report_date") or "").strip()
    return len(rd) >= 8 and rd[4:8] == "1231"


def _is_annual_audit_window(date_str: Optional[str]) -> bool:
    """是否处于年报披露敏感窗口（每年 11 月 ~ 次年 4 月）。"""
    if not date_str:
        month = datetime.now().month
    else:
        try:
            month = int(str(date_str).replace("-", "")[4:6])
        except (TypeError, ValueError):
            month = datetime.now().month
    return month >= 11 or month <= 4


def _count_consecutive_below_price(closes_desc: Sequence[float], line: float) -> int:
    """统计最近连续收盘价低于 line 的交易日数（输入按日期倒序）。"""
    cnt = 0
    for c in closes_desc:
        val = _f(c)
        if val is None or val <= 0:
            break
        if val < line:
            cnt += 1
        else:
            break
    return cnt


def _flag(
    code: str,
    severity: str,
    label: str,
    *,
    hard_block: bool = False,
    dimension: str = "general",
) -> Dict[str, Any]:
    return {
        "code": code,
        "severity": severity,
        "label": label,
        "hard_block": hard_block,
        "dimension": dimension,
    }


def evaluate_trash_stock_risk(
    *,
    code: str,
    name: str = "",
    industry: str = "",
    latest_price: Optional[float] = None,
    below_1_days: int = 0,
    pb_ratio: Optional[float] = None,
    pe_dynamic: Optional[float] = None,
    fina_indicator: Optional[Dict[str, Any]] = None,
    risk_snapshots: Optional[Sequence[Dict[str, Any]]] = None,
    notice_risks: Optional[Sequence[Dict[str, Any]]] = None,
    asof_date: Optional[str] = None,
    config: Optional[TrashStockFilterConfig] = None,
) -> Dict[str, Any]:
    """根据四维清单评估单只 A 股垃圾股风险（纯函数）。"""
    cfg = config or TrashStockFilterConfig()
    flags: List[Dict[str, Any]] = []
    block_reasons: List[str] = []
    score = 0

    def add_flag(
        fcode: str,
        severity: str,
        label: str,
        points: int,
        *,
        hard_block: bool = False,
        dimension: str = "general",
    ) -> None:
        nonlocal score
        flags.append(
            _flag(fcode, severity, label, hard_block=hard_block, dimension=dimension)
        )
        score += points
        if hard_block:
            block_reasons.append(label)

    # ── 维度一：最硬核的红线（ST / 面值 / 退市红线 / 净资产 / 非标审计） ──
    name_s = str(name or "").strip()
    name_u = name_s.upper()
    if cfg.exclude_st and ("ST" in name_u or "退" in name_s):
        add_flag(
            "st_or_delist",
            "high",
            f"ST/退市风险股（{name_s}）",
            100,
            hard_block=True,
            dimension="redline",
        )

    price_f = _f(latest_price)
    if below_1_days >= cfg.min_consecutive_below_1_days:
        add_flag(
            "par_value_delist",
            "high",
            f"连续{below_1_days}日收盘低于{cfg.delist_price_line:.2f}元（面值退市红线）",
            95,
            hard_block=cfg.hard_block_on_par_value_delist,
            dimension="redline",
        )
    elif price_f is not None and 0 < price_f < cfg.delist_price_line:
        add_flag(
            "price_below_1",
            "high",
            f"当前股价低于{cfg.delist_price_line:.2f}元（{price_f:.2f}元，面值风险）",
            55,
            hard_block=False,
            dimension="redline",
        )

    snapshots = list(risk_snapshots or [])
    annual_snaps = [s for s in snapshots if _is_annual_report(s)]
    latest_snap = snapshots[0] if snapshots else None
    latest_annual = annual_snaps[0] if annual_snaps else None

    # 1.1 净资产为负
    if latest_snap:
        net_assets = _f(latest_snap.get("net_assets"))
        if net_assets is not None and net_assets < 0:
            add_flag(
                "negative_net_assets",
                "high",
                f"净资产为负（{net_assets / 1e8:.2f}亿元，资不抵债）",
                90,
                hard_block=cfg.hard_block_on_negative_net_assets,
                dimension="redline",
            )

        # 1.2 非标审计意见（优先看最新年报，其次看最新快照）
        audit_target = latest_annual or latest_snap
        audit_opinion = str(audit_target.get("audit_opinion") or "").strip()
        is_non_std = bool(audit_target.get("is_non_standard_audit")) or _is_non_standard_opinion(
            audit_opinion
        )
        if is_non_std:
            op_label = audit_opinion or "非标准审计意见"
            add_flag(
                "non_standard_audit",
                "high",
                f"非标审计意见（{op_label}）",
                90,
                hard_block=cfg.hard_block_on_non_standard_audit,
                dimension="redline",
            )

    # 1.3 主板“亏损 + 营收低于3亿元”红线
    if latest_annual:
        rev = _f(latest_annual.get("deducted_revenue"))
        if rev is None:
            rev = _f(latest_annual.get("revenue"))
        if rev is None:
            rev = _f(latest_annual.get("total_revenue"))
        profits = [
            p
            for p in (
                _f(latest_annual.get("total_profit")),
                _f(latest_annual.get("net_profit")),
                _f(latest_annual.get("deducted_net_profit")),
            )
            if p is not None
        ]
        min_profit = min(profits) if profits else None
        if rev is not None and min_profit is not None and min_profit < 0 and rev < cfg.min_revenue_yuan:
            add_flag(
                "profit_neg_rev_low",
                "high",
                f"年报亏损且营收低于3亿元（营收{rev / 1e8:.2f}亿，孰低利润{min_profit / 1e8:.2f}亿）",
                90,
                hard_block=cfg.hard_block_on_revenue_profit_redline,
                dimension="redline",
            )

        # 实操规则：股价低于2元且营收逼近3亿元
        if (
            price_f is not None
            and 0 < price_f < cfg.low_price_warn_line
            and rev is not None
            and rev < cfg.near_revenue_line_yuan
        ):
            add_flag(
                "low_price_near_rev_3e8",
                "high",
                f"低价（{price_f:.2f}元）且营收逼近3亿红线（{rev / 1e8:.2f}亿）",
                80,
                hard_block=cfg.hard_block_on_low_price_near_rev,
                dimension="trading",
            )

    # ── 维度二：财务报表排雷（扣非连亏 / 现金流 / 存贷双高 / 负债率 / 商誉 / 质押） ──
    if len(annual_snaps) >= cfg.consecutive_loss_years:
        recent_n = annual_snaps[: cfg.consecutive_loss_years]
        ded_profits = [_f(s.get("deducted_net_profit")) for s in recent_n]
        if all(p is not None and p < 0 for p in ded_profits):
            add_flag(
                "consecutive_deducted_loss",
                "high",
                f"近{cfg.consecutive_loss_years}年扣非净利润连续为负",
                80,
                hard_block=cfg.hard_block_on_3y_deducted_loss,
                dimension="financial",
            )

    if len(annual_snaps) >= cfg.consecutive_neg_ocf_years:
        recent_ocf = [_f(s.get("operating_cash_flow")) for s in annual_snaps[: cfg.consecutive_neg_ocf_years]]
        if all(v is not None and v < 0 for v in recent_ocf):
            add_flag(
                "consecutive_neg_ocf",
                "medium",
                f"近{cfg.consecutive_neg_ocf_years}年经营活动现金流连续为负（纸面富贵风险）",
                25,
                hard_block=False,
                dimension="financial",
            )

    if latest_snap:
        # 资产负债率 > 80%（跳过金融股）
        debt_ratio = _f(latest_snap.get("debt_to_asset_ratio"))
        if debt_ratio is None:
            tl = _f(latest_snap.get("total_liabilities"))
            ta = _f(latest_snap.get("total_assets"))
            if tl is not None and ta is not None and ta > 0:
                debt_ratio = tl / ta * 100.0
        if (
            debt_ratio is not None
            and debt_ratio > cfg.max_debt_ratio
            and not (cfg.skip_debt_ratio_for_financials and is_financial_industry(industry))
        ):
            add_flag(
                "high_debt_ratio",
                "high",
                f"资产负债率过高（{debt_ratio:.1f}% > {cfg.max_debt_ratio:.0f}%）",
                70,
                hard_block=cfg.hard_block_on_debt_ratio,
                dimension="financial",
            )

        # 商誉占净资产 > 30%
        gw_ratio = _f(latest_snap.get("goodwill_to_net_assets_ratio"))
        if gw_ratio is None:
            gw = _f(latest_snap.get("goodwill"))
            na = _f(latest_snap.get("net_assets"))
            if gw is not None and na is not None and na > 0:
                gw_ratio = gw / na * 100.0
        if gw_ratio is not None and gw_ratio > cfg.max_goodwill_ratio:
            add_flag(
                "high_goodwill_ratio",
                "high",
                f"商誉占净资产比例过高（{gw_ratio:.1f}% > {cfg.max_goodwill_ratio:.0f}%）",
                70,
                hard_block=cfg.hard_block_on_goodwill_ratio,
                dimension="financial",
            )

        # 存贷双高
        cash = _f(latest_snap.get("monetary_funds"))
        st_debt = _f(latest_snap.get("short_term_debt"))
        ta = _f(latest_snap.get("total_assets"))
        if (
            cash is not None
            and st_debt is not None
            and ta is not None
            and ta > 0
            and cash > 0
            and (cash / ta * 100.0) >= cfg.cash_to_assets_high_pct
            and (st_debt / cash * 100.0) >= cfg.short_debt_to_cash_high_pct
        ):
            add_flag(
                "cash_and_debt_both_high",
                "medium",
                f"存贷双高特征（货币资金/总资产{cash / ta * 100:.1f}%，短债/货币资金{st_debt / cash * 100:.1f}%）",
                30,
                hard_block=False,
                dimension="financial",
            )

        # 高质押
        pledge = _f(latest_snap.get("pledge_ratio"))
        if pledge is not None and pledge >= cfg.max_pledge_ratio_block:
            add_flag(
                "extreme_pledge_ratio",
                "high",
                f"大股东质押比例极高（{pledge:.1f}%）",
                50,
                hard_block=cfg.hard_block_on_extreme_pledge,
                dimension="financial",
            )
        elif pledge is not None and pledge >= cfg.max_pledge_ratio_warn:
            add_flag(
                "high_pledge_ratio",
                "medium",
                f"大股东质押比例偏高（{pledge:.1f}%）",
                25,
                hard_block=False,
                dimension="financial",
            )

    # 现有 stock_fina_indicator 兜底（即使尚未采集三表也能辅助预警）
    if isinstance(fina_indicator, dict) and fina_indicator:
        roe = _f(fina_indicator.get("roe"))
        if roe is None:
            roe = _f(fina_indicator.get("roe_waa"))
        q_profit_yoy = _f(fina_indicator.get("q_netprofit_yoy"))
        if q_profit_yoy is None:
            q_profit_yoy = _f(fina_indicator.get("q_profit_yoy"))
        if roe is not None and roe < -15.0:
            add_flag(
                "deep_negative_roe",
                "medium",
                f"ROE 严重为负（{roe:.1f}%）",
                25,
                hard_block=False,
                dimension="financial",
            )
        elif roe is not None and roe < 0:
            add_flag(
                "negative_roe",
                "low",
                f"ROE 为负（{roe:.1f}%）",
                10,
                hard_block=False,
                dimension="financial",
            )
        if q_profit_yoy is not None and q_profit_yoy <= -50.0:
            add_flag(
                "sharp_profit_drop",
                "medium",
                f"单季净利润大幅下滑（{q_profit_yoy:.1f}%）",
                20,
                hard_block=False,
                dimension="financial",
            )

    # ── 维度三：公司治理与公告风险 ──
    in_audit_window = _is_annual_audit_window(asof_date)
    for nr in notice_risks or []:
        title = str(nr.get("title") or "").strip()
        kw = str(nr.get("keyword") or "").strip()
        sev = str(nr.get("severity") or "medium").lower()
        pdate = str(nr.get("publish_date") or "")[:10]
        if sev == "high" or (cfg.extra_high_risk_keywords and any(k in title for k in cfg.extra_high_risk_keywords)):
            is_block = cfg.exclude_high_risk_notice and kw in (
                "立案",
                "退市",
                "终止上市",
                "无法表示意见",
                "否定意见",
                "资金占用",
                "违规担保",
                "面值退市",
                "退市风险",
            )
            add_flag(
                "notice_high_risk",
                "high",
                f"重大风险公告（{kw}）：{title[:36]}",
                60 if is_block else 35,
                hard_block=is_block,
                dimension="governance",
            )
        elif in_audit_window and any(akw in title for akw in _AUDIT_CHANGE_KEYWORDS):
            add_flag(
                "audit_firm_change_window",
                "high",
                f"年报窗口期疑似更换审计机构（{pdate}）：{title[:36]}",
                45,
                hard_block=False,
                dimension="governance",
            )
        elif sev == "medium":
            add_flag(
                "notice_medium_risk",
                "medium",
                f"关注公告（{kw}）：{title[:32]}",
                12,
                hard_block=False,
                dimension="governance",
            )

    # ── 维度四：交易与盘面特征 ──
    if price_f is not None and cfg.delist_price_line <= price_f < cfg.low_price_warn_line:
        add_flag(
            "low_price_stock",
            "low",
            f"低价股提示（{price_f:.2f}元 < {cfg.low_price_warn_line:.2f}元）",
            10,
            hard_block=False,
            dimension="trading",
        )
    pb_f = _f(pb_ratio)
    pe_f = _f(pe_dynamic)
    if pe_f is not None and pe_f < 0:
        add_flag(
            "negative_pe",
            "low",
            f"动态市盈率为负（PE={pe_f:.1f}）",
            8,
            hard_block=False,
            dimension="trading",
        )
    if pb_f is not None and pb_f < 0:
        add_flag(
            "negative_pb",
            "high",
            f"市净率为负（PB={pb_f:.2f}，净资产可能为负）",
            70,
            hard_block=cfg.hard_block_on_negative_net_assets,
            dimension="trading",
        )

    score = min(100, score)
    hard_blocked = bool(block_reasons)
    high_cnt = sum(1 for f in flags if f["severity"] == "high")
    mid_cnt = sum(1 for f in flags if f["severity"] == "medium")
    if hard_blocked or high_cnt > 0:
        risk_level = "high"
        risk_label = "高风险"
    elif mid_cnt > 0 or score >= 25:
        risk_level = "medium"
        risk_label = "中度风险"
    elif flags:
        risk_level = "low"
        risk_label = "低风险提示"
    else:
        risk_level = "none"
        risk_label = "无显著排雷信号"

    return {
        "code": str(code).strip(),
        "trash_risk_level": risk_level,
        "trash_risk_label": risk_label,
        "trash_risk_score": score,
        "trash_hard_blocked": hard_blocked,
        "trash_block_reasons": block_reasons,
        "trash_risk_flags": flags,
        "trash_data_coverage": {
            "has_risk_snapshot": bool(snapshots),
            "annual_snapshot_years": len(annual_snaps),
            "has_fina_indicator": bool(fina_indicator),
            "has_notice_risk": bool(notice_risks),
            "has_quote": price_f is not None,
        },
    }


def _chunked(seq: Sequence[str], size: int = 500) -> List[List[str]]:
    return [list(seq[i : i + size]) for i in range(0, len(seq), size)]


def load_trash_filter_context(
    db: Session,
    codes: Sequence[str],
    *,
    asof_date: Optional[str] = None,
    notice_days: int = 90,
) -> Dict[str, Dict[str, Any]]:
    """批量加载垃圾股评估所需上下文（避免 N+1，缺表优雅降级）。"""
    cn_codes = sorted({str(c).strip() for c in codes if is_cn_a_share_code(c)})
    ctx: Dict[str, Dict[str, Any]] = {
        c: {
            "name": "",
            "industry": "",
            "latest_price": None,
            "pb_ratio": None,
            "pe_dynamic": None,
            "below_1_days": 0,
            "fina_indicator": None,
            "risk_snapshots": [],
            "notice_risks": [],
        }
        for c in cn_codes
    }
    if not cn_codes:
        return ctx

    # 1. stock_basic_info（名称 / 行业）
    for batch in _chunked(cn_codes):
        try:
            rows = db.execute(
                text(
                    "SELECT code, name, industry FROM stock_basic_info WHERE code = ANY(:codes)"
                ),
                {"codes": batch},
            ).mappings().all()
            for r in rows:
                c = str(r.get("code") or "").strip()
                if c in ctx:
                    ctx[c]["name"] = str(r.get("name") or "")
                    ctx[c]["industry"] = str(r.get("industry") or "")
        except Exception as e:
            logger.debug("trash_filter basic_info batch failed: %s", e)
            try:
                db.rollback()
            except Exception:
                pass

    # 2. stock_realtime_quote（最新股价 / PB / PE）
    for batch in _chunked(cn_codes):
        try:
            rows = db.execute(
                text(
                    """
                    SELECT DISTINCT ON (code) code, current_price, pb_ratio, pe_dynamic
                    FROM stock_realtime_quote
                    WHERE code = ANY(:codes)
                    ORDER BY code, trade_date DESC
                    """
                ),
                {"codes": batch},
            ).mappings().all()
            for r in rows:
                c = str(r.get("code") or "").strip()
                if c in ctx:
                    ctx[c]["latest_price"] = _f(r.get("current_price"))
                    ctx[c]["pb_ratio"] = _f(r.get("pb_ratio"))
                    ctx[c]["pe_dynamic"] = _f(r.get("pe_dynamic"))
        except Exception as e:
            logger.debug("trash_filter realtime_quote batch failed: %s", e)
            try:
                db.rollback()
            except Exception:
                pass

    # 3. historical_quotes（统计连续收盘低于 1 元天数）
    low_price_candidates = [
        c
        for c, info in ctx.items()
        if info["latest_price"] is None or info["latest_price"] < 1.5
    ]
    for batch in _chunked(low_price_candidates):
        try:
            rows = db.execute(
                text(
                    """
                    SELECT code, close, date
                    FROM (
                        SELECT code, close, date,
                               ROW_NUMBER() OVER (PARTITION BY code ORDER BY date DESC) AS rn
                        FROM historical_quotes
                        WHERE code = ANY(:codes)
                    ) t
                    WHERE rn <= 25
                    ORDER BY code, date DESC
                    """
                ),
                {"codes": batch},
            ).mappings().all()
            grouped: Dict[str, List[float]] = {}
            for r in rows:
                c = str(r.get("code") or "").strip()
                grouped.setdefault(c, []).append(_f(r.get("close")) or 0.0)
            for c, closes in grouped.items():
                if c in ctx:
                    ctx[c]["below_1_days"] = _count_consecutive_below_price(closes, 1.0)
                    if ctx[c]["latest_price"] is None and closes and closes[0] > 0:
                        ctx[c]["latest_price"] = closes[0]
        except Exception as e:
            logger.debug("trash_filter historical_quotes batch failed: %s", e)
            try:
                db.rollback()
            except Exception:
                pass

    # 4. stock_fina_indicator（最新一条）
    for batch in _chunked(cn_codes):
        try:
            rows = db.execute(
                text(
                    """
                    SELECT DISTINCT ON (code)
                           code, end_date, roe, roe_waa, q_profit_yoy, q_netprofit_yoy, q_sales_yoy
                    FROM stock_fina_indicator
                    WHERE code = ANY(:codes)
                    ORDER BY code, end_date DESC
                    """
                ),
                {"codes": batch},
            ).mappings().all()
            for r in rows:
                c = str(r.get("code") or "").strip()
                if c in ctx:
                    ctx[c]["fina_indicator"] = dict(r)
        except Exception as e:
            logger.debug("trash_filter fina_indicator batch failed: %s", e)
            try:
                db.rollback()
            except Exception:
                pass

    # 5. stock_financial_risk_snapshot（阶段二表；未建表或无数据时优雅降级）
    for batch in _chunked(cn_codes):
        try:
            rows = db.execute(
                text(
                    """
                    SELECT code, report_date, report_type,
                           total_revenue, revenue, deducted_revenue,
                           total_profit, net_profit, deducted_net_profit,
                           total_assets, total_liabilities, net_assets,
                           debt_to_asset_ratio, monetary_funds, short_term_debt,
                           accounts_receivable, inventory,
                           goodwill, goodwill_to_net_assets_ratio,
                           operating_cash_flow, pledge_ratio,
                           audit_opinion, is_non_standard_audit
                    FROM (
                        SELECT *,
                               ROW_NUMBER() OVER (PARTITION BY code ORDER BY report_date DESC) AS rn
                        FROM stock_financial_risk_snapshot
                        WHERE code = ANY(:codes)
                    ) t
                    WHERE rn <= 8
                    ORDER BY code, report_date DESC
                    """
                ),
                {"codes": batch},
            ).mappings().all()
            for r in rows:
                c = str(r.get("code") or "").strip()
                if c in ctx:
                    ctx[c]["risk_snapshots"].append(dict(r))
        except Exception as e:
            logger.debug("trash_filter risk_snapshot batch skipped: %s", e)
            try:
                db.rollback()
            except Exception:
                pass
            break

    # 6. stock_notice_report（近 N 天公告风险扫描）
    ref_dt = datetime.now()
    if asof_date:
        try:
            ref_dt = datetime.strptime(str(asof_date)[:10], "%Y-%m-%d")
        except ValueError:
            pass
    since = (ref_dt - timedelta(days=max(7, int(notice_days)))).strftime("%Y-%m-%d")
    for batch in _chunked(cn_codes):
        try:
            rows = db.execute(
                text(
                    """
                    SELECT code, notice_title, notice_type, publish_date
                    FROM stock_notice_report
                    WHERE code = ANY(:codes)
                      AND publish_date >= :since
                    ORDER BY code, publish_date DESC
                    """
                ),
                {"codes": batch, "since": since},
            ).mappings().all()
            grouped_n: Dict[str, List[Dict[str, Any]]] = {}
            for r in rows:
                c = str(r.get("code") or "").strip()
                grouped_n.setdefault(c, []).append(dict(r))
            for c, nrows in grouped_n.items():
                if c in ctx:
                    ctx[c]["notice_risks"] = scan_notice_risks(nrows[:40])
        except Exception as e:
            logger.debug("trash_filter notice_report batch failed: %s", e)
            try:
                db.rollback()
            except Exception:
                pass

    return ctx


def apply_trash_stock_filter(
    db: Session,
    items: Sequence[Dict[str, Any]],
    *,
    code_key: str = "code",
    name_key: str = "name",
    price_key: Optional[str] = None,
    asof_date: Optional[str] = None,
    mode: str = "hard",
    config: Optional[TrashStockFilterConfig] = None,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """
    统一对选股策略结果列表执行垃圾股排雷：
    - mode="hard"：硬过滤直接剔除高危标的，同时给保留标的打上风险提示标签。
    - mode="shadow"：仅打标提示，不剔除任何股票。
    - mode="off"：跳过。

    返回: (处理后的列表, 统计摘要 dict)
    """
    mode_n = str(mode or "hard").strip().lower()
    if mode_n == "off" or not items:
        return list(items), {
            "mode": mode_n,
            "input_count": len(items),
            "output_count": len(items),
            "blocked_count": 0,
            "warned_count": 0,
            "blocked_samples": [],
        }

    cfg = config or TrashStockFilterConfig()
    codes = [str(it.get(code_key) or "").strip() for it in items if it.get(code_key)]
    ctx_map = load_trash_filter_context(
        db, codes, asof_date=asof_date, notice_days=cfg.notice_days
    )

    out: List[Dict[str, Any]] = []
    blocked_samples: List[Dict[str, Any]] = []
    blocked_count = 0
    warned_count = 0

    for it in items:
        row = dict(it)
        code = str(row.get(code_key) or "").strip()
        if not is_cn_a_share_code(code):
            out.append(row)
            continue

        cinfo = ctx_map.get(code) or {}
        name = str(row.get(name_key) or cinfo.get("name") or "")
        price = cinfo.get("latest_price")
        if price_key and row.get(price_key) is not None:
            pf = _f(row.get(price_key))
            if pf is not None and pf > 0:
                price = pf

        res = evaluate_trash_stock_risk(
            code=code,
            name=name,
            industry=str(cinfo.get("industry") or ""),
            latest_price=price,
            below_1_days=int(cinfo.get("below_1_days") or 0),
            pb_ratio=cinfo.get("pb_ratio"),
            pe_dynamic=cinfo.get("pe_dynamic"),
            fina_indicator=cinfo.get("fina_indicator"),
            risk_snapshots=cinfo.get("risk_snapshots"),
            notice_risks=cinfo.get("notice_risks"),
            asof_date=asof_date,
            config=cfg,
        )

        # 无论 hard 还是 shadow，均附加结构化打标字段
        row["trash_risk_level"] = res["trash_risk_level"]
        row["trash_risk_label"] = res["trash_risk_label"]
        row["trash_risk_score"] = res["trash_risk_score"]
        row["trash_hard_blocked"] = res["trash_hard_blocked"]
        row["trash_block_reasons"] = res["trash_block_reasons"]
        row["trash_risk_flags"] = res["trash_risk_flags"]
        row["trash_data_coverage"] = res["trash_data_coverage"]

        if res["trash_risk_level"] in ("high", "medium"):
            warned_count += 1

        if res["trash_hard_blocked"] and mode_n == "hard":
            blocked_count += 1
            if len(blocked_samples) < 20:
                blocked_samples.append(
                    {
                        "code": code,
                        "name": name,
                        "reasons": res["trash_block_reasons"],
                    }
                )
            continue

        out.append(row)

    stats = {
        "mode": mode_n,
        "input_count": len(items),
        "output_count": len(out),
        "blocked_count": blocked_count,
        "warned_count": warned_count,
        "blocked_samples": blocked_samples,
    }
    return out, stats


def filter_codes_exclude_trash(
    db: Session,
    codes: Sequence[str],
    *,
    asof_date: Optional[str] = None,
    config: Optional[TrashStockFilterConfig] = None,
) -> Tuple[List[str], Dict[str, List[str]]]:
    """供策略前置初筛使用：剔除触发硬过滤红线的 A 股代码。"""
    if not codes:
        return [], {}
    cfg = config or TrashStockFilterConfig()
    ctx_map = load_trash_filter_context(
        db, codes, asof_date=asof_date, notice_days=cfg.notice_days
    )
    kept: List[str] = []
    blocked_map: Dict[str, List[str]] = {}
    for raw in codes:
        c = str(raw or "").strip()
        if not is_cn_a_share_code(c):
            kept.append(raw)
            continue
        cinfo = ctx_map.get(c) or {}
        res = evaluate_trash_stock_risk(
            code=c,
            name=str(cinfo.get("name") or ""),
            industry=str(cinfo.get("industry") or ""),
            latest_price=cinfo.get("latest_price"),
            below_1_days=int(cinfo.get("below_1_days") or 0),
            pb_ratio=cinfo.get("pb_ratio"),
            pe_dynamic=cinfo.get("pe_dynamic"),
            fina_indicator=cinfo.get("fina_indicator"),
            risk_snapshots=cinfo.get("risk_snapshots"),
            notice_risks=cinfo.get("notice_risks"),
            asof_date=asof_date,
            config=cfg,
        )
        if res["trash_hard_blocked"]:
            blocked_map[c] = res["trash_block_reasons"]
        else:
            kept.append(raw)
    return kept, blocked_map
