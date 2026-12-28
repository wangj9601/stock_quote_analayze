# -*- coding: utf-8 -*-
"""A 股垃圾股排雷过滤引擎（v2：分板块退市新规 + 时点防未来函数 + 正交数据完整度）。

覆盖四个维度：
1. 分板块退市红线：ST/*ST/退市整理、面值退市（沪深5日/北交10日提前阻断）、
   分板块“亏损+营收红线”（主板3亿/双创1亿/北交0.5亿）、分板块市值退市红线
   （主板5亿/双创3亿/北交1.5亿内部风控）、净资产为负、财报/内控非标审计意见。
2. 财务报表排雷：近3年扣非净利润连亏（科创板-U豁免硬阻断）、经营现金流连负、
   存贷双高、非金融类资产负债率>80%、商誉占净资产>30%、质押率预警。
3. 公司治理与监管：双窗口公告扫描（365天重大治理+90天常规）、去简称+单关键词豁免、
   同事件类型去重计分；年报窗口期（11月~次年4月）更换会计师事务所提权。
4. 交易与盘面特征：分板块20日均成交额流动性预警、低价与市值联动（互斥防叠分）。

设计原则：
- 纯函数 `evaluate_trash_stock_risk` 与 DB 批量加载 `load_trash_filter_context` 分离。
- 风险等级（`trash_risk_level`）与数据完整度（`trash_data_completeness`）正交解耦。
- 所有历史日期查询严格执行 `asof_date` 时点截断，防未来函数。
- 表缺失或部分字段缺失时优雅降级，并显式记录到 `trash_data_coverage`。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from sqlalchemy import text
from sqlalchemy.orm import Session

from backend_core.analysis.fundamental_flags import (
    cn_board_segment_of,
    detect_cn_board,
    parse_asof_date,
    scan_notice_risks,
)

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

# 高经营杠杆行业（精确匹配本地行业名，放宽总负债率一刀切，改按有息负债与现金短债比评估）
_HIGH_LEVERAGE_INDUSTRIES = (
    "建筑装饰",
    "机场航运",
    "军工装备",
    "船舶制造",
)

# 长账期行业（豁免静态应收占比>50%误报，注意不误排除工程机械）
_LONG_RECEIVABLE_INDUSTRIES = (
    "建筑装饰",
    "软件开发",
    "IT服务",
    "军工装备",
    "军工电子",
    "环保",
)

# 天然高存货行业（豁免静态存货/总资产>40%误报）
_HIGH_INVENTORY_INDUSTRIES = (
    "房地产开发",
    "房地产",
    "白酒",
    "建筑装饰",
    "珠宝首饰",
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

_SEVERE_IC_AUDIT_KEYWORDS = (
    "无法表示意见",
    "否定意见",
)

_MODERATE_IC_AUDIT_KEYWORDS = (
    "保留意见",
    "强调事项",
    "带强调事项",
)

# 重大治理长窗口 SQL 粗筛词（先在 SQL 层筛选再限条，防止 40 条截断挤出立案/重整公告）
_MAJOR_NOTICE_SQL_PATTERNS = (
    "%立案%",
    "%退市%",
    "%终止上市%",
    "%破产%",
    "%重整%",
    "%资金占用%",
    "%违规担保%",
    "%无法表示意见%",
    "%否定意见%",
    "%风险警示%",
)

# 板块退市与风控阈值表（单位：元 / 交易日）
BOARD_RULES: Dict[str, Dict[str, Any]] = {
    "MAIN": {
        "label": "沪深主板",
        "min_revenue_yuan": 3.0e8,
        "near_revenue_yuan": 3.5e8,
        "min_mv_redline_yuan": 5.0e8,       # 2024-10-30 起施行；此前 3.0e8
        "min_mv_redline_pre_20241030": 3.0e8,
        "mv_warn_5d_yuan": 6.0e8,
        "mv_warn_latest_yuan": 8.0e8,
        "mv_warn_points": 45,
        "mv_redline_days": 20,
        "par_value_block_days": 5,          # 内部风控提前（法定 20 日）
        "liq_warn_yuan": 3.0e7,             # 3000 万
        "liq_severe_yuan": 1.5e7,           # 1500 万
        "mv_is_internal_rule": False,
    },
    "CYB": {
        "label": "创业板",
        "min_revenue_yuan": 1.0e8,
        "near_revenue_yuan": 1.3e8,
        "min_mv_redline_yuan": 3.0e8,
        "min_mv_redline_pre_20241030": 3.0e8,
        "mv_warn_5d_yuan": 3.5e8,
        "mv_warn_latest_yuan": 5.0e8,
        "mv_warn_points": 45,
        "mv_redline_days": 20,
        "par_value_block_days": 5,
        "liq_warn_yuan": 3.0e7,
        "liq_severe_yuan": 1.5e7,
        "mv_is_internal_rule": False,
    },
    "KCB": {
        "label": "科创板",
        "min_revenue_yuan": 1.0e8,
        "near_revenue_yuan": 1.3e8,
        "min_mv_redline_yuan": 3.0e8,
        "min_mv_redline_pre_20241030": 3.0e8,
        "mv_warn_5d_yuan": 3.5e8,
        "mv_warn_latest_yuan": 5.0e8,
        "mv_warn_points": 45,
        "mv_redline_days": 20,
        "par_value_block_days": 5,
        "liq_warn_yuan": 3.0e7,
        "liq_severe_yuan": 1.5e7,
        "mv_is_internal_rule": False,
    },
    "BJ": {
        "label": "北交所",
        "min_revenue_yuan": 0.5e8,
        "near_revenue_yuan": 0.7e8,
        "min_mv_redline_yuan": 1.5e8,       # 内部风控线（法定仅第四套标准 60 日 < 3 亿）
        "min_mv_redline_pre_20241030": 1.5e8,
        "mv_warn_5d_yuan": 2.0e8,
        "mv_warn_latest_yuan": 3.0e8,
        "mv_warn_points": 35,
        "mv_redline_days": 20,
        "par_value_block_days": 10,         # 内部风控（法定 60 日）
        "liq_warn_yuan": 8.0e6,             # 800 万
        "liq_severe_yuan": 3.0e6,           # 300 万
        "mv_is_internal_rule": True,
    },
}


def get_board_rule(board: str, asof_date: Optional[str] = None) -> Dict[str, Any]:
    """返回指定板块与时点对应的退市/风控阈值配置。"""
    key = board if board in BOARD_RULES else "MAIN"
    rule = dict(BOARD_RULES[key])
    dt = parse_asof_date(asof_date)
    if key == "MAIN" and dt is not None and dt < datetime(2024, 10, 30):
        rule["min_mv_redline_yuan"] = rule["min_mv_redline_pre_20241030"]
    return rule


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


def _classify_ic_opinion(opinion: str, is_non_std_flag: Optional[bool]) -> str:
    """内控审计意见分类：'severe'（否定/无法表示）| 'moderate'（保留/强调）| 'clean' | 'unknown'。"""
    op = str(opinion or "").strip()
    if op:
        if "标准无保留" in op:
            return "clean"
        if any(kw in op for kw in _SEVERE_IC_AUDIT_KEYWORDS):
            return "severe"
        if any(kw in op for kw in _MODERATE_IC_AUDIT_KEYWORDS):
            return "moderate"
        if "无保留意见" in op:
            return "clean"
        if "非标" in op:
            return "severe"
    if is_non_std_flag is True:
        return "severe"
    if is_non_std_flag is False:
        return "clean"
    return "unknown"


@dataclass
class TrashStockFilterConfig:
    """垃圾股排雷过滤阈值配置。"""

    exclude_st: bool = True
    delist_price_line: float = 1.0
    min_consecutive_below_1_days: Optional[int] = None  # None 时按板块规则（沪深5日/北交10日）
    low_price_warn_line: float = 2.0
    low_price_mv_cap_yuan: float = 50e8  # 仅对总市值 < 50 亿的低价股触发低价提示
    min_revenue_yuan: Optional[float] = None  # None 时按板块规则（主板3亿/双创1亿/北交0.5亿）
    near_revenue_line_yuan: Optional[float] = None  # None 时按板块规则
    max_debt_ratio: float = 80.0  # 非金融类资产负债率上限（%）
    max_goodwill_ratio: float = 30.0  # 商誉占净资产比例上限（%）
    consecutive_loss_years: int = 3  # 近 3 年扣非净利润连亏
    consecutive_neg_ocf_years: int = 2  # 连续经营现金流为负年数预警
    max_pledge_ratio_warn: float = 30.0  # 全公司质押比例预警（总股本口径，%）
    max_pledge_ratio_block: float = 50.0  # 全公司质押比例极高（总股本口径，%）
    cash_to_assets_high_pct: float = 20.0  # 存贷双高：货币资金/总资产 >= 20%
    short_debt_to_cash_high_pct: float = 50.0  # 存贷双高（兼容旧口径）：短期借款/货币资金 >= 50%
    notice_days: int = 90
    major_notice_days: int = 365  # 重大治理公告长窗口
    exclude_high_risk_notice: bool = True
    hard_block_on_non_standard_audit: bool = True
    hard_block_on_non_standard_ic_audit: bool = True
    hard_block_on_negative_net_assets: bool = True
    hard_block_on_revenue_profit_redline: bool = True
    hard_block_on_mv_delist: bool = True
    hard_block_on_debt_ratio: bool = True
    hard_block_on_goodwill_ratio: bool = True
    hard_block_on_3y_deducted_loss: bool = True
    hard_block_on_low_price_near_rev: bool = True
    hard_block_on_par_value_delist: bool = True
    hard_block_on_extreme_pledge: bool = False  # 默认预警，strict 模式开启硬过滤
    hard_block_on_illiquid: bool = False  # 默认预警，strict 模式开启硬过滤
    hard_block_on_severe_cash_short_debt: bool = True  # 现金短债比 < 0.5 且有息负债率 > 40%
    hard_block_on_low_interest_cash_debt: bool = False  # 存贷双高且年化存款利率 < 1%，strict 开启
    skip_debt_ratio_for_financials: bool = True
    exempt_kcb_u_3y_loss_block: bool = True  # 科创板 -U 未盈利标识豁免 3 年扣非连亏硬阻断
    strict_prev_day_ann: bool = False  # True 时公告日次日生效（回测收盘前决策）
    extra_high_risk_keywords: Tuple[str, ...] = field(default_factory=tuple)

    @classmethod
    def standard(cls) -> "TrashStockFilterConfig":
        """全局默认标准预设。"""
        return cls()

    @classmethod
    def strict(cls) -> "TrashStockFilterConfig":
        """严格预设（白马/成长策略：开启极高质押、极低流动性与存贷低息异常硬过滤）。"""
        return cls(
            hard_block_on_extreme_pledge=True,
            hard_block_on_illiquid=True,
            hard_block_on_low_interest_cash_debt=True,
        )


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
    dt = parse_asof_date(date_str)
    month = dt.month if dt is not None else datetime.now().month
    return month >= 11 or month <= 4


def _is_earnings_calendar_window(date_str: Optional[str]) -> Tuple[bool, str]:
    """是否处于 A 股财报日历高危窗口（1月15~31日业绩预告期 / 4月1~30日年报决战期）。"""
    dt = parse_asof_date(date_str) or datetime.now()
    if dt.month == 1 and 15 <= dt.day <= 31:
        return True, "1月业绩预告高危窗口"
    if dt.month == 4:
        return True, "4月年报决战高危窗口"
    return False, ""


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
    score: int = 0,
) -> Dict[str, Any]:
    return {
        "code": code,
        "severity": severity,
        "label": label,
        "hard_block": hard_block,
        "dimension": dimension,
        "score": score,
    }


def evaluate_trash_stock_risk(
    *,
    code: str,
    name: str = "",
    industry: str = "",
    latest_price: Optional[float] = None,
    below_1_days: int = 0,
    total_mv_yuan: Optional[float] = None,
    below_mv_redline_days: int = 0,
    below_mv_warn_days: int = 0,
    avg_amount_20d_yuan: Optional[float] = None,
    valid_trade_days_20d: Optional[int] = None,
    pb_ratio: Optional[float] = None,
    pe_dynamic: Optional[float] = None,
    fina_indicator: Optional[Dict[str, Any]] = None,
    risk_snapshots: Optional[Sequence[Dict[str, Any]]] = None,
    pledge_info: Optional[Dict[str, Any]] = None,
    earnings_forecast: Optional[Dict[str, Any]] = None,
    notice_risks: Optional[Sequence[Dict[str, Any]]] = None,
    asof_date: Optional[str] = None,
    query_errors: Optional[Sequence[str]] = None,
    asof_limitations: Optional[Sequence[str]] = None,
    config: Optional[TrashStockFilterConfig] = None,
) -> Dict[str, Any]:
    """根据四维清单评估单只 A 股垃圾股风险（纯函数）。"""
    cfg = config or TrashStockFilterConfig()
    code_s = str(code or "").strip()
    board = detect_cn_board(code_s)
    brule = get_board_rule(board, asof_date=asof_date)

    eff_min_rev = cfg.min_revenue_yuan if cfg.min_revenue_yuan is not None else float(brule["min_revenue_yuan"])
    eff_near_rev = cfg.near_revenue_line_yuan if cfg.near_revenue_line_yuan is not None else float(brule["near_revenue_yuan"])
    eff_below_1_block_days = (
        cfg.min_consecutive_below_1_days
        if cfg.min_consecutive_below_1_days is not None
        else int(brule["par_value_block_days"])
    )
    mv_redline = float(brule["min_mv_redline_yuan"])
    mv_redline_days_req = int(brule["mv_redline_days"])
    mv_warn_5d = float(brule["mv_warn_5d_yuan"])
    mv_warn_latest = float(brule["mv_warn_latest_yuan"])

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
            _flag(
                fcode,
                severity,
                label,
                hard_block=hard_block,
                dimension=dimension,
                score=points,
            )
        )
        score += points
        if hard_block:
            block_reasons.append(label)

    # ── 维度一：最硬核的红线（ST / 面值 / 市值 / 分板块营收 / 净资产 / 双非标审计） ──
    name_s = str(name or "").strip()
    name_u = name_s.upper()
    is_kcb_u = (board == "KCB") and ("-U" in name_u or name_u.endswith("U"))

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
    mv_f = _f(total_mv_yuan)

    # 1.0 面值与低价互斥四档判定（绝不叠分）
    if below_1_days >= eff_below_1_block_days:
        rule_tag = "内部风控提前阻断" if board == "BJ" or eff_below_1_block_days < 20 else "面值退市红线"
        add_flag(
            "par_value_delist",
            "high",
            f"连续{below_1_days}日收盘低于{cfg.delist_price_line:.2f}元（{rule_tag}）",
            95,
            hard_block=cfg.hard_block_on_par_value_delist,
            dimension="redline",
        )
    elif price_f is not None and 0 < price_f < cfg.delist_price_line:
        add_flag(
            "price_below_1",
            "high",
            f"当前股价低于{cfg.delist_price_line:.2f}元（{price_f:.2f}元，面值高危）",
            65,
            hard_block=False,
            dimension="redline",
        )
    elif price_f is not None and cfg.delist_price_line <= price_f < 1.2 and (mv_f is None or mv_f < 30e8):
        add_flag(
            "price_near_1",
            "medium",
            f"低价逼近面值（{price_f:.2f}元 < 1.20元）",
            30,
            hard_block=False,
            dimension="trading",
        )
    elif (
        price_f is not None
        and 1.2 <= price_f < cfg.low_price_warn_line
        and (mv_f is None or mv_f < cfg.low_price_mv_cap_yuan)
    ):
        add_flag(
            "low_price_stock",
            "low",
            f"低价中小盘提示（{price_f:.2f}元 < {cfg.low_price_warn_line:.2f}元）",
            10,
            hard_block=False,
            dimension="trading",
        )

    # 1.0.b 分板块市值退市红线与预警
    if below_mv_redline_days >= mv_redline_days_req:
        tag = "内部市值风控红线" if brule["mv_is_internal_rule"] else f"{brule['label']}市值退市红线"
        add_flag(
            "mv_delist_redline",
            "high",
            f"连续{below_mv_redline_days}日总市值低于{mv_redline / 1e8:.1f}亿元（{tag}）",
            95,
            hard_block=cfg.hard_block_on_mv_delist,
            dimension="redline",
        )
    elif below_mv_warn_days >= 5 or (mv_f is not None and 0 < mv_f < mv_warn_latest):
        mv_str = f"{mv_f / 1e8:.2f}亿" if mv_f is not None else f"<{mv_warn_5d / 1e8:.1f}亿"
        add_flag(
            "mv_delist_warning",
            "high" if (mv_f is not None and mv_f < mv_redline) else "medium",
            f"总市值逼近{brule['label']}风控线（当前{mv_str}，预警线{mv_warn_latest / 1e8:.1f}亿）",
            int(brule["mv_warn_points"]),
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

        # 1.2 财报非标审计意见（优先看最新年报，其次看最新快照；支持三态 None）
        audit_target = latest_annual or latest_snap
        audit_opinion = str(audit_target.get("audit_opinion") or "").strip()
        raw_non_std = audit_target.get("is_non_standard_audit")
        is_non_std = (raw_non_std is True) or _is_non_standard_opinion(audit_opinion)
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

        # 1.2.b 内控审计意见分级
        ic_opinion = str(audit_target.get("internal_control_opinion") or "").strip()
        ic_cls = _classify_ic_opinion(ic_opinion, audit_target.get("is_non_standard_ic_audit"))
        if ic_cls == "severe":
            add_flag(
                "non_standard_ic_audit",
                "high",
                f"内控审计非标（{ic_opinion or '否定/无法表示意见'}）",
                90,
                hard_block=cfg.hard_block_on_non_standard_ic_audit,
                dimension="redline",
            )
        elif ic_cls == "moderate":
            add_flag(
                "ic_audit_attention",
                "medium",
                f"内控审计关注（{ic_opinion}）",
                30,
                hard_block=False,
                dimension="redline",
            )

    # 1.3 分板块“亏损 + 营收低于红线”
    has_deducted_rev = False
    if latest_annual:
        ded_rev = _f(latest_annual.get("deducted_revenue"))
        has_deducted_rev = ded_rev is not None
        rev = ded_rev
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
        if rev is not None and min_profit is not None and min_profit < 0 and rev < eff_min_rev:
            add_flag(
                "profit_neg_rev_low",
                "high",
                f"{brule['label']}年报亏损且营收低于{eff_min_rev / 1e8:.1f}亿（营收{rev / 1e8:.2f}亿，孰低利润{min_profit / 1e8:.2f}亿）",
                90,
                hard_block=cfg.hard_block_on_revenue_profit_redline,
                dimension="redline",
            )
        elif (
            not has_deducted_rev
            and rev is not None
            and min_profit is not None
            and min_profit < 0
            and eff_min_rev <= rev < eff_min_rev * 1.25
        ):
            add_flag(
                "rev_near_redline_no_deducted",
                "high",
                f"亏损且原始营收逼近{brule['label']}红线（{rev / 1e8:.2f}亿），缺少扣除后营收核验",
                50,
                hard_block=False,
                dimension="redline",
            )

        # 低价且营收逼近当前板块红线（同步要求亏损或中小盘，防止误杀双创盈利股）
        if (
            price_f is not None
            and 0 < price_f < cfg.low_price_warn_line
            and rev is not None
            and rev < eff_near_rev
            and ((min_profit is not None and min_profit < 0) or (mv_f is None or mv_f < 50e8))
        ):
            add_flag(
                "low_price_near_rev_3e8",
                "high",
                f"低价（{price_f:.2f}元）且营收逼近{brule['label']}红线（{rev / 1e8:.2f}亿 < {eff_near_rev / 1e8:.1f}亿）",
                80,
                hard_block=cfg.hard_block_on_low_price_near_rev,
                dimension="trading",
            )

    # ── 维度二：财务报表排雷（扣非连亏 / 现金流 / 存贷双高 / 负债率 / 商誉 / 质押） ──
    if len(annual_snaps) >= cfg.consecutive_loss_years:
        recent_n = annual_snaps[: cfg.consecutive_loss_years]
        ded_profits = [_f(s.get("deducted_net_profit")) for s in recent_n]
        if all(p is not None and p < 0 for p in ded_profits):
            if is_kcb_u and cfg.exempt_kcb_u_3y_loss_block:
                add_flag(
                    "kcb_u_consecutive_loss",
                    "low",
                    f"科创板未盈利(-U)近{cfg.consecutive_loss_years}年扣非连亏（豁免硬阻断）",
                    15,
                    hard_block=False,
                    dimension="financial",
                )
            else:
                add_flag(
                    "consecutive_deducted_loss",
                    "high",
                    f"近{cfg.consecutive_loss_years}年扣非净利润连续为负",
                    80,
                    hard_block=cfg.hard_block_on_3y_deducted_loss,
                    dimension="financial",
                )

    has_neg_ocf_flag = False
    if len(annual_snaps) >= cfg.consecutive_neg_ocf_years:
        recent_ocf = [_f(s.get("operating_cash_flow")) for s in annual_snaps[: cfg.consecutive_neg_ocf_years]]
        if all(v is not None and v < 0 for v in recent_ocf):
            has_neg_ocf_flag = True
            add_flag(
                "consecutive_neg_ocf",
                "medium",
                f"近{cfg.consecutive_neg_ocf_years}年经营活动现金流连续为负（纸面富贵风险）",
                25,
                hard_block=False,
                dimension="financial",
            )

    is_fin = is_financial_industry(industry)
    ind_s = str(industry or "").strip()
    is_high_lev_ind = any(k in ind_s for k in _HIGH_LEVERAGE_INDUSTRIES)
    is_long_rec_ind = any(k in ind_s for k in _LONG_RECEIVABLE_INDUSTRIES)
    is_high_inv_ind = any(k in ind_s for k in _HIGH_INVENTORY_INDUSTRIES)

    if latest_snap:
        ta = _f(latest_snap.get("total_assets"))
        cash = _f(latest_snap.get("monetary_funds"))
        st_loan = _f(latest_snap.get("short_term_debt"))
        due_1y = _f(latest_snap.get("non_current_liab_due_1y"))
        st_bond = _f(latest_snap.get("short_bond_payable"))
        ib_debt = _f(latest_snap.get("interest_bearing_debt"))
        ib_debt_ratio = (ib_debt / ta * 100.0) if (ib_debt is not None and ta is not None and ta > 0) else None

        st_parts = [v for v in (st_loan, due_1y, st_bond) if v is not None]
        short_ib_debt = sum(st_parts) if st_parts else None
        cash_to_short_debt = (
            (cash / short_ib_debt)
            if (cash is not None and short_ib_debt is not None and short_ib_debt > 0)
            else None
        )

        # 2.1 现金短债比与有息负债压力（非金融适用）
        if not is_fin and cash_to_short_debt is not None and ib_debt_ratio is not None:
            if cash_to_short_debt < 0.5 and ib_debt_ratio > 40.0:
                add_flag(
                    "severe_cash_short_debt",
                    "high",
                    f"偿债能力极弱（现金短债比{cash_to_short_debt:.2f}，有息负债率{ib_debt_ratio:.1f}%）",
                    75,
                    hard_block=cfg.hard_block_on_severe_cash_short_debt,
                    dimension="financial",
                )
            elif cash_to_short_debt < 0.8 and ib_debt_ratio > 25.0:
                add_flag(
                    "low_cash_short_debt",
                    "medium",
                    f"短期偿债偏紧（现金短债比{cash_to_short_debt:.2f}，有息负债率{ib_debt_ratio:.1f}%）",
                    30,
                    hard_block=False,
                    dimension="financial",
                )

        # 2.2 总资产负债率 > 80%（金融豁免；高经营杠杆行业放宽；其他行业结合有息负债分级）
        debt_ratio = _f(latest_snap.get("debt_to_asset_ratio"))
        if debt_ratio is None:
            tl = _f(latest_snap.get("total_liabilities"))
            if tl is not None and ta is not None and ta > 0:
                debt_ratio = tl / ta * 100.0
        if (
            debt_ratio is not None
            and debt_ratio > cfg.max_debt_ratio
            and not (cfg.skip_debt_ratio_for_financials and is_fin)
            and not is_high_lev_ind
        ):
            has_ib_data = ib_debt_ratio is not None or cash_to_short_debt is not None
            if has_ib_data and not (
                (ib_debt_ratio is not None and ib_debt_ratio > 35.0)
                or (cash_to_short_debt is not None and cash_to_short_debt < 1.0)
            ):
                add_flag(
                    "high_debt_ratio_operating",
                    "medium",
                    f"总负债率偏高（{debt_ratio:.1f}%），但有息负债可控（无息经营负债为主）",
                    25,
                    hard_block=False,
                    dimension="financial",
                )
            else:
                add_flag(
                    "high_debt_ratio",
                    "high",
                    f"资产负债率过高（{debt_ratio:.1f}% > {cfg.max_debt_ratio:.0f}%）",
                    70,
                    hard_block=cfg.hard_block_on_debt_ratio,
                    dimension="financial",
                )

        # 2.3 商誉占净资产分级（>50% 极端直接硬阻断；30%~50% 结合年报 ROE 与扣非同比分级）
        gw_ratio = _f(latest_snap.get("goodwill_to_net_assets_ratio"))
        if gw_ratio is None:
            gw = _f(latest_snap.get("goodwill"))
            na = _f(latest_snap.get("net_assets"))
            if gw is not None and na is not None and na > 0:
                gw_ratio = gw / na * 100.0
        if gw_ratio is not None and gw_ratio > 50.0:
            add_flag(
                "high_goodwill_ratio",
                "high",
                f"商誉占净资产比例极高（{gw_ratio:.1f}% > 50%）",
                75,
                hard_block=cfg.hard_block_on_goodwill_ratio,
                dimension="financial",
            )
        elif gw_ratio is not None and gw_ratio > cfg.max_goodwill_ratio:
            # 检查最新年报盈利质量（避免用一季报 ROE 误判）
            ann_roe: Optional[float] = None
            ann_ded_yoy: Optional[float] = None
            ann_ded_pos = False
            if latest_annual:
                a_np = _f(latest_annual.get("net_profit"))
                a_na = _f(latest_annual.get("net_assets"))
                a_ded = _f(latest_annual.get("deducted_net_profit"))
                if a_np is not None and a_na is not None and a_na > 0:
                    ann_roe = a_np / a_na * 100.0
                if a_ded is not None and a_ded > 0:
                    ann_ded_pos = True
                    if len(annual_snaps) >= 2:
                        prev_ded = _f(annual_snaps[1].get("deducted_net_profit"))
                        if prev_ded is not None and prev_ded > 0:
                            ann_ded_yoy = (a_ded - prev_ded) / prev_ded * 100.0
            healthy_goodwill = (
                ann_roe is not None
                and ann_roe >= 8.0
                and ann_ded_pos
                and (ann_ded_yoy is None or ann_ded_yoy > -15.0)
            )
            if healthy_goodwill:
                add_flag(
                    "goodwill_watch_healthy",
                    "medium",
                    f"商誉占比偏高（{gw_ratio:.1f}%），但年报ROE稳健（{ann_roe:.1f}%）暂不硬阻断",
                    20,
                    hard_block=False,
                    dimension="financial",
                )
            else:
                add_flag(
                    "high_goodwill_ratio",
                    "high",
                    f"商誉占净资产比例过高（{gw_ratio:.1f}% > {cfg.max_goodwill_ratio:.0f}%）",
                    70,
                    hard_block=cfg.hard_block_on_goodwill_ratio,
                    dimension="financial",
                )

        # 2.4 存贷双高与年化低息资金异常（金融行业豁免）
        if not is_fin and cash is not None and ta is not None and ta > 0 and cash > 0 and (cash / ta * 100.0) >= cfg.cash_to_assets_high_pct:
            is_cd_high = False
            cd_desc = ""
            if ib_debt is not None and (ib_debt / ta * 100.0) >= cfg.cash_to_assets_high_pct:
                is_cd_high = True
                cd_desc = f"货币资金/总资产{cash / ta * 100:.1f}%，有息负债/总资产{ib_debt / ta * 100:.1f}%"
            elif st_loan is not None and (st_loan / cash * 100.0) >= cfg.short_debt_to_cash_high_pct:
                is_cd_high = True
                cd_desc = f"货币资金/总资产{cash / ta * 100:.1f}%，短债/货币资金{st_loan / cash * 100:.1f}%"

            if is_cd_high:
                # 严格使用最新年报的财务费用-利息收入（FE_INTEREST_INCOME）计算年化隐含存款利率
                implied_rate: Optional[float] = None
                if latest_annual:
                    ann_ii = _f(latest_annual.get("interest_income"))
                    ann_cash = _f(latest_annual.get("monetary_funds"))
                    prev_cash = _f(annual_snaps[1].get("monetary_funds")) if len(annual_snaps) >= 2 else None
                    avg_cash = (
                        (ann_cash + prev_cash) / 2.0
                        if (ann_cash is not None and prev_cash is not None and (ann_cash + prev_cash) > 0)
                        else ann_cash
                    )
                    if ann_ii is not None and avg_cash is not None and avg_cash > 0:
                        implied_rate = ann_ii / avg_cash * 100.0

                if implied_rate is not None and implied_rate < 1.0:
                    add_flag(
                        "cash_debt_low_interest",
                        "high",
                        f"存贷双高且年化利息收益率极低（{cd_desc}，隐含存款利率{implied_rate:.2f}%）",
                        60,
                        hard_block=cfg.hard_block_on_low_interest_cash_debt,
                        dimension="financial",
                    )
                else:
                    add_flag(
                        "cash_and_debt_both_high",
                        "medium",
                        f"存贷双高特征（{cd_desc}）",
                        30,
                        hard_block=False,
                        dimension="financial",
                    )

        # 2.5 疑似资金占用：其他应收款 / 总资产 > 10%（高危预警，不直接硬阻断）
        if not is_fin and ta is not None and ta > 0:
            orece = _f(latest_snap.get("other_receivables"))
            if orece is not None and (orece / ta * 100.0) > 10.0:
                add_flag(
                    "suspect_other_receivables",
                    "high",
                    f"疑似大股东资金占用风险（其他应收款/总资产{orece / ta * 100:.1f}% > 10%）",
                    50,
                    hard_block=False,
                    dimension="financial",
                )

            # 2.6 存货异常（排除地产/白酒/建筑/珠宝）
            inv = _f(latest_snap.get("inventory"))
            if not is_high_inv_ind and inv is not None and (inv / ta * 100.0) > 40.0:
                add_flag(
                    "high_inventory_ratio",
                    "medium",
                    f"存货占比过高（存货/总资产{inv / ta * 100:.1f}% > 40%）",
                    20,
                    hard_block=False,
                    dimension="financial",
                )

    # 2.7 应收账款畸高（严格使用年报营收作分母，防止一季报累计营收误报）
    if not is_fin and latest_annual:
        ar = _f(latest_annual.get("accounts_receivable"))
        ann_rev = _f(latest_annual.get("revenue")) or _f(latest_annual.get("total_revenue"))
        if ar is not None and ann_rev is not None and ann_rev > 0:
            ar_ratio = ar / ann_rev * 100.0
            ar_growth_gap = False
            if len(annual_snaps) >= 2:
                prev_ar = _f(annual_snaps[1].get("accounts_receivable"))
                prev_rev = _f(annual_snaps[1].get("revenue")) or _f(annual_snaps[1].get("total_revenue"))
                if prev_ar is not None and prev_ar > 0 and prev_rev is not None and prev_rev > 0:
                    ar_yoy = (ar - prev_ar) / prev_ar * 100.0
                    rev_yoy = (ann_rev - prev_rev) / prev_rev * 100.0
                    if (ar_yoy - rev_yoy) >= 30.0 and ar_ratio > 30.0:
                        ar_growth_gap = True
            if (not is_long_rec_ind and ar_ratio > 50.0) or ar_growth_gap:
                add_flag(
                    "high_accounts_receivable",
                    "medium",
                    f"应收账款偏高（年报应收/营收{ar_ratio:.1f}%）",
                    25,
                    hard_block=False,
                    dimension="financial",
                )

    # 2.8 近 3 年盈利含金量（净现比 < 0.5，仅在累计净利润 > 1000 万时评估；与连负现金流不重复叠分）
    if not is_fin and len(annual_snaps) >= 3:
        nps = [_f(s.get("net_profit")) for s in annual_snaps[:3]]
        ocfs = [_f(s.get("operating_cash_flow")) for s in annual_snaps[:3]]
        if all(v is not None for v in nps) and all(v is not None for v in ocfs):
            sum_np = sum(nps)  # type: ignore[arg-type]
            sum_ocf = sum(ocfs)  # type: ignore[arg-type]
            if sum_np > 1e7 and (sum_ocf / sum_np) < 0.5:
                add_flag(
                    "low_ocf_to_profit",
                    "medium",
                    f"近3年盈利含金量不足（累计净现比{sum_ocf / sum_np:.2f} < 0.50）",
                    0 if has_neg_ocf_flag else 25,
                    hard_block=False,
                    dimension="financial",
                )

    # 质押率（优先独立质押表，其次快照字段；按全公司总股本口径）
    pledge = _f((pledge_info or {}).get("pledge_ratio"))
    if pledge is None and latest_snap:
        pledge = _f(latest_snap.get("pledge_ratio"))
    if pledge is not None and pledge >= cfg.max_pledge_ratio_block:
        add_flag(
            "extreme_pledge_ratio",
            "high",
            f"全公司质押比例极高（{pledge:.1f}%，总股本口径）",
            55,
            hard_block=cfg.hard_block_on_extreme_pledge,
            dimension="financial",
        )
    elif pledge is not None and pledge >= cfg.max_pledge_ratio_warn:
        add_flag(
            "high_pledge_ratio",
            "medium",
            f"全公司质押比例偏高（{pledge:.1f}%，总股本口径）",
            25,
            hard_block=False,
            dimension="financial",
        )

    # 现有 stock_fina_indicator 兜底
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

    # ── 维度三：公司治理与公告风险（同事件类型去重，防止多次进展公告叠分） ──
    in_audit_window = _is_annual_audit_window(asof_date)
    seen_notice_events: Set[str] = set()
    event_counts: Dict[str, int] = {}
    for nr in notice_risks or []:
        et = str(nr.get("event_type") or nr.get("keyword") or "other")
        event_counts[et] = event_counts.get(et, 0) + 1

    for nr in notice_risks or []:
        title = str(nr.get("title") or "").strip()
        kw = str(nr.get("keyword") or "").strip()
        et = str(nr.get("event_type") or kw or "other")
        sev = str(nr.get("severity") or "medium").lower()
        pdate = str(nr.get("publish_date") or "")[:10]
        if et in seen_notice_events:
            continue
        seen_notice_events.add(et)
        cnt_suffix = f"（共{event_counts[et]}条）" if event_counts.get(et, 1) > 1 else ""

        if sev == "high" or (cfg.extra_high_risk_keywords and any(k in title for k in cfg.extra_high_risk_keywords)):
            hb_cand = nr.get("hard_block_candidate")
            if hb_cand is None:
                hb_cand = kw in (
                    "立案",
                    "退市",
                    "退市风险警示",
                    "终止上市",
                    "无法表示意见",
                    "否定意见",
                    "资金占用",
                    "违规担保",
                    "面值退市",
                    "退市风险",
                    "内控非标",
                )
            is_block = bool(cfg.exclude_high_risk_notice and hb_cand)
            add_flag(
                f"notice_high_{et}" if et != "other" else "notice_high_risk",
                "high",
                f"重大风险公告（{kw}）{cnt_suffix}：{title[:36]}",
                60 if is_block else 35,
                hard_block=is_block,
                dimension="governance",
            )
        elif in_audit_window and (et == "audit_change" or any(akw in title for akw in _AUDIT_CHANGE_KEYWORDS)):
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
                f"关注公告（{kw}）{cnt_suffix}：{title[:32]}",
                12,
                hard_block=False,
                dimension="governance",
            )

    # ── 维度四：交易与盘面特征（分板块流动性红线 + 估值异常） ──
    avg_amt = _f(avg_amount_20d_yuan)
    is_new_listing = valid_trade_days_20d is not None and valid_trade_days_20d < 10
    if avg_amt is not None and avg_amt > 0 and not is_new_listing:
        liq_severe = float(brule["liq_severe_yuan"])
        liq_warn = float(brule["liq_warn_yuan"])
        if avg_amt < liq_severe:
            add_flag(
                "severe_illiquidity",
                "high",
                f"流动性枯竭（{brule['label']}20日均成交{avg_amt / 1e4:.0f}万 < {liq_severe / 1e4:.0f}万）",
                45,
                hard_block=cfg.hard_block_on_illiquid,
                dimension="trading",
            )
        elif avg_amt < liq_warn:
            add_flag(
                "low_liquidity",
                "medium",
                f"流动性偏弱（{brule['label']}20日均成交{avg_amt / 1e4:.0f}万 < {liq_warn / 1e4:.0f}万）",
                20,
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

    # ── 业绩预告风险（首亏 / 续亏 / 深度预减） ──
    has_forecast_loss = False
    if isinstance(earnings_forecast, dict) and earnings_forecast:
        ftype = str(earnings_forecast.get("forecast_type") or "").strip()
        chg_min = _f(earnings_forecast.get("change_pct_min"))
        rd_f = str(earnings_forecast.get("report_date") or "")
        if ftype in ("首亏", "续亏"):
            has_forecast_loss = True
            pts = 35 if ftype == "续亏" else 25
            add_flag(
                "forecast_loss",
                "high" if ftype == "续亏" else "medium",
                f"业绩预告{ftype}（报告期{rd_f or '最新'}）",
                pts,
                hard_block=False,
                dimension="financial",
            )
        elif ftype in ("预减", "略减") and chg_min is not None and chg_min <= -50.0:
            add_flag(
                "forecast_sharp_drop",
                "medium",
                f"业绩预告大幅下滑（{ftype} {chg_min:.1f}%）",
                15,
                hard_block=False,
                dimension="financial",
            )

    # ── A 股日历效应动态加权（1月15~31日 / 4月1~30日，上限 +15 分） ──
    in_cal_win, cal_label = _is_earnings_calendar_window(asof_date)
    if in_cal_win:
        triggered_codes = {f["code"] for f in flags}
        cal_trigger = has_forecast_loss or bool(
            triggered_codes
            & {
                "profit_neg_rev_low",
                "rev_near_redline_no_deducted",
                "low_price_near_rev_3e8",
                "consecutive_deducted_loss",
                "kcb_u_consecutive_loss",
            }
        )
        if cal_trigger:
            add_flag(
                "calendar_high_risk_window",
                "medium",
                f"处于{cal_label}且存在亏损/营收逼近红线风险",
                15,
                hard_block=False,
                dimension="governance",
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

    # ── 正交输出：数据完整度评估（绝不覆盖风险等级） ──
    q_errors = list(query_errors or [])
    missing_items: List[str] = []
    if not snapshots:
        missing_items.append("financial_risk_snapshot")
    else:
        if len(annual_snaps) < cfg.consecutive_loss_years:
            missing_items.append("annual_reports_3y")
        audit_t = latest_annual or latest_snap
        if not (audit_t and (audit_t.get("audit_opinion") or audit_t.get("is_non_standard_audit") is not None)):
            missing_items.append("audit_opinion")
        if not has_deducted_rev:
            missing_items.append("deducted_revenue")
    if mv_f is None:
        missing_items.append("total_mv")
    if pledge is None:
        missing_items.append("pledge_ratio")
    if not industry:
        missing_items.append("industry")

    if q_errors:
        completeness = "error"
    elif not snapshots:
        completeness = "minimal"
    elif any(k in missing_items for k in ("annual_reports_3y", "audit_opinion", "total_mv")):
        completeness = "partial"
    else:
        completeness = "full"

    return {
        "code": code_s,
        "board": board,
        "board_label": brule["label"],
        "trash_risk_level": risk_level,
        "trash_risk_label": risk_label,
        "trash_risk_score": score,
        "trash_hard_blocked": hard_blocked,
        "trash_block_reasons": block_reasons,
        "trash_risk_flags": flags,
        "trash_data_completeness": completeness,
        "trash_data_coverage": {
            "board": board,
            "board_label": brule["label"],
            "completeness": completeness,
            "has_risk_snapshot": bool(snapshots),
            "annual_snapshot_years": len(annual_snaps),
            "has_deducted_revenue": has_deducted_rev,
            "has_fina_indicator": bool(fina_indicator),
            "has_notice_risk": bool(notice_risks),
            "has_quote": price_f is not None,
            "total_mv_yuan": round(mv_f, 2) if mv_f is not None else None,
            "avg_amount_20d_yuan": round(avg_amt, 2) if avg_amt is not None else None,
            "missing_items": missing_items,
            "query_errors": q_errors,
            "asof_limitations": list(asof_limitations or []),
        },
    }


def _chunked(seq: Sequence[str], size: int = 500) -> List[List[str]]:
    return [list(seq[i : i + size]) for i in range(0, len(seq), size)]


def _visibility_sql(date_col: str = "report_date", ann_col: str = "ann_date") -> str:
    """生成财报有效可见日 SQL 表达式（法定披露截止日兜底，杜绝未来函数）。"""
    return f"""
        CASE
          WHEN {ann_col} IS NOT NULL AND {ann_col} <> '' THEN {ann_col}
          WHEN SUBSTRING({date_col}, 5, 4) = '1231' THEN (CAST(SUBSTRING({date_col}, 1, 4) AS INT) + 1)::TEXT || '0430'
          WHEN SUBSTRING({date_col}, 5, 4) = '0331' THEN SUBSTRING({date_col}, 1, 4) || '0430'
          WHEN SUBSTRING({date_col}, 5, 4) = '0630' THEN SUBSTRING({date_col}, 1, 4) || '0831'
          WHEN SUBSTRING({date_col}, 5, 4) = '0930' THEN SUBSTRING({date_col}, 1, 4) || '1031'
          ELSE {date_col}
        END
    """


def load_trash_filter_context(
    db: Session,
    codes: Sequence[str],
    *,
    asof_date: Optional[str] = None,
    notice_days: int = 90,
    major_notice_days: int = 365,
    strict_prev_day_ann: bool = False,
) -> Dict[str, Dict[str, Any]]:
    """批量加载垃圾股评估所需上下文（防 N+1、严格 asof_date 时点截断、缺表优雅降级）。"""
    cn_codes = sorted({str(c).strip() for c in codes if is_cn_a_share_code(c)})
    ctx: Dict[str, Dict[str, Any]] = {
        c: {
            "name": "",
            "industry": "",
            "total_shares": None,
            "latest_price": None,
            "quote_date": None,
            "pb_ratio": None,
            "pe_dynamic": None,
            "below_1_days": 0,
            "total_mv_yuan": None,
            "below_mv_redline_days": 0,
            "below_mv_warn_days": 0,
            "avg_amount_20d_yuan": None,
            "valid_trade_days_20d": None,
            "fina_indicator": None,
            "risk_snapshots": [],
            "pledge_info": None,
            "earnings_forecast": None,
            "notice_risks": [],
            "query_errors": [],
            "asof_limitations": [],
        }
        for c in cn_codes
    }
    if not cn_codes:
        return ctx

    now_dt = datetime.now()
    parsed_asof = parse_asof_date(asof_date) if asof_date else None
    is_historical_query = False
    if asof_date and parsed_asof is None:
        for c in cn_codes:
            ctx[c]["query_errors"].append(f"invalid_asof_date:{asof_date}")
        ref_dt = now_dt
    elif parsed_asof is not None:
        ref_dt = parsed_asof
        is_historical_query = parsed_asof.date() < now_dt.date()
    else:
        ref_dt = now_dt

    asof_iso = ref_dt.strftime("%Y-%m-%d")
    asof_ymd = ref_dt.strftime("%Y%m%d")
    ann_cmp = "<" if strict_prev_day_ann else "<="

    if is_historical_query:
        for c in cn_codes:
            ctx[c]["asof_limitations"] = ["current_st_name_used", "current_total_shares_used"]

    # 1. stock_basic_info（名称 / 行业 / 总股本）
    for batch in _chunked(cn_codes):
        try:
            rows = db.execute(
                text(
                    "SELECT code, name, industry, total_shares FROM stock_basic_info WHERE code = ANY(:codes)"
                ),
                {"codes": batch},
            ).mappings().all()
            for r in rows:
                c = str(r.get("code") or "").strip()
                if c in ctx:
                    ctx[c]["name"] = str(r.get("name") or "")
                    ctx[c]["industry"] = str(r.get("industry") or "")
                    ctx[c]["total_shares"] = _f(r.get("total_shares"))
        except Exception as e:
            logger.debug("trash_filter basic_info batch failed: %s", e)
            for c in batch:
                ctx[c]["query_errors"].append("basic_info_query_failed")
            try:
                db.rollback()
            except Exception:
                pass

    # 2. stock_realtime_quote（仅非历史查询时参考，且稍后与 historical_quotes 比较日期取较新者）
    if not is_historical_query:
        for batch in _chunked(cn_codes):
            try:
                rows = db.execute(
                    text(
                        """
                        SELECT DISTINCT ON (code) code, current_price, pb_ratio, pe_dynamic,
                               SUBSTRING(CAST(trade_date AS TEXT), 1, 10) AS qdate
                        FROM stock_realtime_quote
                        WHERE code = ANY(:codes)
                          AND SUBSTRING(CAST(trade_date AS TEXT), 1, 10) <= :asof_iso
                        ORDER BY code, trade_date DESC
                        """
                    ),
                    {"codes": batch, "asof_iso": asof_iso},
                ).mappings().all()
                for r in rows:
                    c = str(r.get("code") or "").strip()
                    if c in ctx:
                        ctx[c]["latest_price"] = _f(r.get("current_price"))
                        ctx[c]["quote_date"] = str(r.get("qdate") or "")[:10] or None
                        ctx[c]["pb_ratio"] = _f(r.get("pb_ratio"))
                        ctx[c]["pe_dynamic"] = _f(r.get("pe_dynamic"))
            except Exception as e:
                logger.debug("trash_filter realtime_quote batch failed: %s", e)
                for c in batch:
                    ctx[c]["query_errors"].append("realtime_quote_query_failed")
                try:
                    db.rollback()
                except Exception:
                    pass

    # 3. historical_quotes（全量股票用 LATERAL 高效取 date <= asof_iso 最近 25 个交易日）
    for batch in _chunked(cn_codes, size=300):
        try:
            rows = db.execute(
                text(
                    """
                    SELECT u.code, h.close, h.amount, SUBSTRING(CAST(h.date AS TEXT), 1, 10) AS hdate
                    FROM UNNEST(CAST(:codes AS TEXT[])) AS u(code)
                    JOIN LATERAL (
                        SELECT close, amount, date
                        FROM historical_quotes
                        WHERE code = u.code
                          AND SUBSTRING(CAST(date AS TEXT), 1, 10) <= :asof_iso
                        ORDER BY date DESC
                        LIMIT 25
                    ) h ON TRUE
                    ORDER BY u.code, h.date DESC
                    """
                ),
                {"codes": batch, "asof_iso": asof_iso},
            ).mappings().all()
            grouped: Dict[str, List[Dict[str, Any]]] = {}
            for r in rows:
                c = str(r.get("code") or "").strip()
                grouped.setdefault(c, []).append(
                    {
                        "close": _f(r.get("close")),
                        "amount": _f(r.get("amount")),
                        "date": str(r.get("hdate") or "")[:10],
                    }
                )
            for c, bars in grouped.items():
                if c not in ctx or not bars:
                    continue
                closes = [b["close"] for b in bars if b["close"] is not None and b["close"] > 0]
                ctx[c]["below_1_days"] = _count_consecutive_below_price(closes, 1.0)

                # 比较历史行情日期与实时行情日期，取较新者（历史查询直接用不复权收盘价）
                latest_hist_date = bars[0]["date"]
                latest_hist_close = bars[0]["close"]
                rt_date = ctx[c]["quote_date"]
                if latest_hist_close is not None and latest_hist_close > 0:
                    if is_historical_query or ctx[c]["latest_price"] is None or (rt_date and latest_hist_date > rt_date):
                        ctx[c]["latest_price"] = latest_hist_close
                        ctx[c]["quote_date"] = latest_hist_date

                # 近 20 日均成交额（排除停牌 0 成交与空值）
                valid_amts = [b["amount"] for b in bars[:20] if b["amount"] is not None and b["amount"] > 0]
                ctx[c]["valid_trade_days_20d"] = len(valid_amts)
                if valid_amts:
                    ctx[c]["avg_amount_20d_yuan"] = sum(valid_amts) / len(valid_amts)

                # 市值与连续低市值天数（基于 total_shares × 收盘价）
                shares = ctx[c]["total_shares"]
                if shares is not None and shares > 0:
                    eff_price = ctx[c]["latest_price"]
                    if eff_price is not None and eff_price > 0:
                        ctx[c]["total_mv_yuan"] = eff_price * shares
                    board = detect_cn_board(c)
                    brule = get_board_rule(board, asof_date=asof_iso)
                    mv_series = [cl * shares for cl in closes]
                    ctx[c]["below_mv_redline_days"] = _count_consecutive_below_price(
                        mv_series, float(brule["min_mv_redline_yuan"])
                    )
                    ctx[c]["below_mv_warn_days"] = _count_consecutive_below_price(
                        mv_series, float(brule["mv_warn_5d_yuan"])
                    )
        except Exception as e:
            logger.debug("trash_filter historical_quotes batch failed: %s", e)
            for c in batch:
                ctx[c]["query_errors"].append("historical_quotes_query_failed")
            try:
                db.rollback()
            except Exception:
                pass

    # 4. stock_fina_indicator（严格按法定可见日 <= asof_ymd 截断）
    fina_vis_sql = _visibility_sql("end_date", "ann_date")
    for batch in _chunked(cn_codes):
        try:
            rows = db.execute(
                text(
                    f"""
                    SELECT DISTINCT ON (code)
                           code, end_date, ann_date, roe, roe_waa, q_profit_yoy, q_netprofit_yoy, q_sales_yoy
                    FROM stock_fina_indicator
                    WHERE code = ANY(:codes)
                      AND ({fina_vis_sql}) {ann_cmp} :asof_ymd
                    ORDER BY code, end_date DESC
                    """
                ),
                {"codes": batch, "asof_ymd": asof_ymd},
            ).mappings().all()
            for r in rows:
                c = str(r.get("code") or "").strip()
                if c in ctx:
                    ctx[c]["fina_indicator"] = dict(r)
        except Exception as e:
            logger.debug("trash_filter fina_indicator batch failed: %s", e)
            for c in batch:
                ctx[c]["query_errors"].append("fina_indicator_query_failed")
            try:
                db.rollback()
            except Exception:
                pass

    # 5. stock_financial_risk_snapshot（按可见日截断，且保证至少 4 期年报 + 最新季报）
    snap_vis_sql = _visibility_sql("report_date", "ann_date")
    for batch in _chunked(cn_codes):
        try:
            rows = db.execute(
                text(
                    f"""
                    WITH visible AS (
                        SELECT code, report_date, ann_date, report_type,
                               total_revenue, revenue, deducted_revenue,
                               total_profit, net_profit, deducted_net_profit,
                               total_assets, total_liabilities, net_assets,
                               debt_to_asset_ratio, monetary_funds, short_term_debt,
                               non_current_liab_due_1y, short_bond_payable,
                               long_term_debt, interest_bearing_debt,
                               accounts_receivable, other_receivables, other_receivables_source,
                               inventory, goodwill, goodwill_to_net_assets_ratio,
                               interest_income, interest_expense,
                               operating_cash_flow, pledge_ratio,
                               audit_opinion, is_non_standard_audit,
                               internal_control_opinion, is_non_standard_ic_audit, audit_ann_date,
                               ROW_NUMBER() OVER (PARTITION BY code ORDER BY report_date DESC) AS rn_all,
                               ROW_NUMBER() OVER (
                                   PARTITION BY code, CASE WHEN SUBSTRING(report_date, 5, 4) = '1231' THEN 1 ELSE 0 END
                                   ORDER BY report_date DESC
                               ) AS rn_kind
                        FROM stock_financial_risk_snapshot
                        WHERE code = ANY(:codes)
                          AND ({snap_vis_sql}) {ann_cmp} :asof_ymd
                    )
                    SELECT *
                    FROM visible
                    WHERE rn_all <= 4
                       OR (SUBSTRING(report_date, 5, 4) = '1231' AND rn_kind <= 4)
                    ORDER BY code, report_date DESC
                    """
                ),
                {"codes": batch, "asof_ymd": asof_ymd},
            ).mappings().all()
            for r in rows:
                c = str(r.get("code") or "").strip()
                if c in ctx:
                    ctx[c]["risk_snapshots"].append(dict(r))
        except Exception as e:
            logger.debug("trash_filter risk_snapshot batch skipped: %s", e)
            for c in batch:
                ctx[c]["query_errors"].append("risk_snapshot_query_failed")
            try:
                db.rollback()
            except Exception:
                pass
            break

    # 5b. stock_pledge_ratio_history（独立质押历史表：取 <= asof_ymd 且 45 天内最新一条）
    pledge_min_ymd = (ref_dt - timedelta(days=45)).strftime("%Y%m%d")
    for batch in _chunked(cn_codes):
        try:
            rows = db.execute(
                text(
                    """
                    SELECT DISTINCT ON (code) code, trade_date, pledge_ratio, pledge_count, pledge_shares
                    FROM stock_pledge_ratio_history
                    WHERE code = ANY(:codes)
                      AND trade_date <= :asof_ymd
                      AND trade_date >= :min_ymd
                    ORDER BY code, trade_date DESC
                    """
                ),
                {"codes": batch, "asof_ymd": asof_ymd, "min_ymd": pledge_min_ymd},
            ).mappings().all()
            for r in rows:
                c = str(r.get("code") or "").strip()
                if c in ctx:
                    ctx[c]["pledge_info"] = dict(r)
        except Exception as e:
            logger.debug("trash_filter pledge_history batch skipped: %s", e)
            try:
                db.rollback()
            except Exception:
                pass
            break

    # 5c. stock_earnings_forecast（业绩预告表：取 ann_date <= asof_ymd 且 120 天内最新一条）
    forecast_min_ymd = (ref_dt - timedelta(days=120)).strftime("%Y%m%d")
    for batch in _chunked(cn_codes):
        try:
            rows = db.execute(
                text(
                    f"""
                    SELECT DISTINCT ON (code)
                           code, report_date, ann_date, forecast_type, predict_indicator,
                           change_pct_min, change_pct_max, predict_amount_min, predict_amount_max
                    FROM stock_earnings_forecast
                    WHERE code = ANY(:codes)
                      AND ann_date {ann_cmp} :asof_ymd
                      AND ann_date >= :min_ymd
                    ORDER BY code, ann_date DESC, report_date DESC
                    """
                ),
                {"codes": batch, "asof_ymd": asof_ymd, "min_ymd": forecast_min_ymd},
            ).mappings().all()
            for r in rows:
                c = str(r.get("code") or "").strip()
                if c in ctx:
                    ctx[c]["earnings_forecast"] = dict(r)
        except Exception as e:
            logger.debug("trash_filter earnings_forecast batch skipped: %s", e)
            try:
                db.rollback()
            except Exception:
                pass
            break

    # 6. stock_notice_report（双窗口 SQL：365天重大治理先筛选 + 90天常规窗口，均带 asof_iso 上界）
    since_regular = (ref_dt - timedelta(days=max(7, int(notice_days)))).strftime("%Y-%m-%d")
    since_major = (ref_dt - timedelta(days=max(90, int(major_notice_days)))).strftime("%Y-%m-%d")
    major_like_clause = " OR ".join(f"notice_title LIKE :mp{i}" for i in range(len(_MAJOR_NOTICE_SQL_PATTERNS)))
    major_like_params = {f"mp{i}": pat for i, pat in enumerate(_MAJOR_NOTICE_SQL_PATTERNS)}

    for batch in _chunked(cn_codes):
        try:
            # 6a. 重大治理长窗口（先过滤关键词再限条，防 40 条截断）
            major_rows = db.execute(
                text(
                    f"""
                    SELECT code, notice_title, notice_type, publish_date
                    FROM (
                        SELECT code, notice_title, notice_type, publish_date,
                               ROW_NUMBER() OVER (PARTITION BY code ORDER BY publish_date DESC) AS rn
                        FROM stock_notice_report
                        WHERE code = ANY(:codes)
                          AND SUBSTRING(CAST(publish_date AS TEXT), 1, 10) >= :since_major
                          AND SUBSTRING(CAST(publish_date AS TEXT), 1, 10) <= :asof_iso
                          AND ({major_like_clause})
                    ) t
                    WHERE rn <= 20
                    ORDER BY code, publish_date DESC
                    """
                ),
                {
                    "codes": batch,
                    "since_major": since_major,
                    "asof_iso": asof_iso,
                    **major_like_params,
                },
            ).mappings().all()

            # 6b. 常规风险窗口（90天）
            reg_rows = db.execute(
                text(
                    """
                    SELECT code, notice_title, notice_type, publish_date
                    FROM (
                        SELECT code, notice_title, notice_type, publish_date,
                               ROW_NUMBER() OVER (PARTITION BY code ORDER BY publish_date DESC) AS rn
                        FROM stock_notice_report
                        WHERE code = ANY(:codes)
                          AND SUBSTRING(CAST(publish_date AS TEXT), 1, 10) >= :since_reg
                          AND SUBSTRING(CAST(publish_date AS TEXT), 1, 10) <= :asof_iso
                    ) t
                    WHERE rn <= 40
                    ORDER BY code, publish_date DESC
                    """
                ),
                {"codes": batch, "since_reg": since_regular, "asof_iso": asof_iso},
            ).mappings().all()

            grouped_n: Dict[str, List[Dict[str, Any]]] = {}
            for r in major_rows:
                c = str(r.get("code") or "").strip()
                grouped_n.setdefault(c, []).append(dict(r))
            for r in reg_rows:
                c = str(r.get("code") or "").strip()
                grouped_n.setdefault(c, []).append(dict(r))
            for c, nrows in grouped_n.items():
                if c in ctx:
                    ctx[c]["notice_risks"] = scan_notice_risks(nrows, max_items=12)
        except Exception as e:
            logger.debug("trash_filter notice_report batch failed: %s", e)
            for c in batch:
                ctx[c]["query_errors"].append("notice_report_query_failed")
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
    - mode="hard"：硬过滤直接剔除高危标的，同时给保留标的打上风险提示标签与数据完整度。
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
            "completeness_breakdown": {},
            "board_breakdown": {},
        }

    cfg = config or TrashStockFilterConfig()
    codes = [str(it.get(code_key) or "").strip() for it in items if it.get(code_key)]
    ctx_map = load_trash_filter_context(
        db,
        codes,
        asof_date=asof_date,
        notice_days=cfg.notice_days,
        major_notice_days=cfg.major_notice_days,
        strict_prev_day_ann=cfg.strict_prev_day_ann,
    )

    out: List[Dict[str, Any]] = []
    blocked_samples: List[Dict[str, Any]] = []
    blocked_count = 0
    warned_count = 0
    completeness_breakdown: Dict[str, int] = {"full": 0, "partial": 0, "minimal": 0, "error": 0}
    board_breakdown: Dict[str, Dict[str, int]] = {}

    for it in items:
        row = dict(it)
        code = str(row.get(code_key) or "").strip()
        if not is_cn_a_share_code(code):
            out.append(row)
            continue

        cinfo = ctx_map.get(code) or {}
        name = str(row.get(name_key) or cinfo.get("name") or "")
        price = cinfo.get("latest_price")
        if price_key and row.get(price_key) is not None and not asof_date:
            pf = _f(row.get(price_key))
            if pf is not None and pf > 0:
                price = pf

        res = evaluate_trash_stock_risk(
            code=code,
            name=name,
            industry=str(cinfo.get("industry") or ""),
            latest_price=price,
            below_1_days=int(cinfo.get("below_1_days") or 0),
            total_mv_yuan=cinfo.get("total_mv_yuan"),
            below_mv_redline_days=int(cinfo.get("below_mv_redline_days") or 0),
            below_mv_warn_days=int(cinfo.get("below_mv_warn_days") or 0),
            avg_amount_20d_yuan=cinfo.get("avg_amount_20d_yuan"),
            valid_trade_days_20d=cinfo.get("valid_trade_days_20d"),
            pb_ratio=cinfo.get("pb_ratio"),
            pe_dynamic=cinfo.get("pe_dynamic"),
            fina_indicator=cinfo.get("fina_indicator"),
            risk_snapshots=cinfo.get("risk_snapshots"),
            pledge_info=cinfo.get("pledge_info"),
            earnings_forecast=cinfo.get("earnings_forecast"),
            notice_risks=cinfo.get("notice_risks"),
            asof_date=asof_date,
            query_errors=cinfo.get("query_errors"),
            asof_limitations=cinfo.get("asof_limitations"),
            config=cfg,
        )

        # 无论 hard 还是 shadow，均附加结构化打标字段与数据完整度
        row["trash_risk_level"] = res["trash_risk_level"]
        row["trash_risk_label"] = res["trash_risk_label"]
        row["trash_risk_score"] = res["trash_risk_score"]
        row["trash_hard_blocked"] = res["trash_hard_blocked"]
        row["trash_block_reasons"] = res["trash_block_reasons"]
        row["trash_risk_flags"] = res["trash_risk_flags"]
        row["trash_data_completeness"] = res["trash_data_completeness"]
        row["trash_data_coverage"] = res["trash_data_coverage"]

        comp = res["trash_data_completeness"]
        completeness_breakdown[comp] = completeness_breakdown.get(comp, 0) + 1
        bkey = res["board"]
        bstat = board_breakdown.setdefault(bkey, {"input": 0, "blocked": 0, "warned": 0})
        bstat["input"] += 1

        if res["trash_risk_level"] in ("high", "medium"):
            warned_count += 1
            bstat["warned"] += 1

        if res["trash_hard_blocked"] and mode_n == "hard":
            blocked_count += 1
            bstat["blocked"] += 1
            if len(blocked_samples) < 20:
                blocked_samples.append(
                    {
                        "code": code,
                        "name": name,
                        "board": bkey,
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
        "completeness_breakdown": completeness_breakdown,
        "board_breakdown": board_breakdown,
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
        db,
        codes,
        asof_date=asof_date,
        notice_days=cfg.notice_days,
        major_notice_days=cfg.major_notice_days,
        strict_prev_day_ann=cfg.strict_prev_day_ann,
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
            total_mv_yuan=cinfo.get("total_mv_yuan"),
            below_mv_redline_days=int(cinfo.get("below_mv_redline_days") or 0),
            below_mv_warn_days=int(cinfo.get("below_mv_warn_days") or 0),
            avg_amount_20d_yuan=cinfo.get("avg_amount_20d_yuan"),
            valid_trade_days_20d=cinfo.get("valid_trade_days_20d"),
            pb_ratio=cinfo.get("pb_ratio"),
            pe_dynamic=cinfo.get("pe_dynamic"),
            fina_indicator=cinfo.get("fina_indicator"),
            risk_snapshots=cinfo.get("risk_snapshots"),
            pledge_info=cinfo.get("pledge_info"),
            earnings_forecast=cinfo.get("earnings_forecast"),
            notice_risks=cinfo.get("notice_risks"),
            asof_date=asof_date,
            query_errors=cinfo.get("query_errors"),
            asof_limitations=cinfo.get("asof_limitations"),
            config=cfg,
        )
        if res["trash_hard_blocked"]:
            blocked_map[c] = res["trash_block_reasons"]
        else:
            kept.append(raw)
    return kept, blocked_map


_TRASH_DETAIL_KEYS = (
    "code",
    "trash_risk_level",
    "trash_risk_label",
    "trash_risk_score",
    "trash_hard_blocked",
    "trash_block_reasons",
    "trash_risk_flags",
    "trash_data_completeness",
    "trash_data_coverage",
)


def evaluate_stock_trash_detail(
    db: Session,
    *,
    code: str,
    name: str = "",
    asof_date: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """个股详情用：按选股页同一套垃圾股排雷引擎打标，不剔除标的。"""
    code_s = str(code or "").strip().upper()
    if code_s.endswith((".SH", ".SZ", ".BJ")):
        code_s = code_s[:-3]
    for prefix in ("SH", "SZ", "BJ"):
        if code_s.startswith(prefix) and len(code_s) > len(prefix):
            code_s = code_s[len(prefix):]
            break
    if not code_s or not is_cn_a_share_code(code_s):
        return None
    try:
        rows, _stats = apply_trash_stock_filter(
            db,
            [{"code": code_s, "name": name or ""}],
            mode="shadow",
            asof_date=asof_date,
        )
    except Exception as exc:
        logger.warning("evaluate_stock_trash_detail failed code=%s: %s", code_s, exc)
        return None
    if not rows:
        return None
    row = rows[0] if isinstance(rows[0], dict) else {}
    if not row.get("trash_risk_level") and not row.get("trash_risk_flags"):
        return None
    return {k: row.get(k) for k in _TRASH_DETAIL_KEYS}
