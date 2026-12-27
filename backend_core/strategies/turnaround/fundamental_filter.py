# -*- coding: utf-8 -*-
"""困境反转独立策略：第一层硬排雷 + 第二层基本面造血与拐点评估（纯函数）。

特点：
- 不依赖任何其他策略模块。
- 原生适配本地 `stock_fina_indicator`（多期增速/ROE）与 `stock_notice_report`（公告标题）。
- 对尚未入库的扩展字段（扣除后营收、毛利率序列、经营现金流、资产负债率、
  货币资金/有息负债、商誉占比、大股东质押率）提供完整钩子：
  有值则严格执行过滤，缺失则写入 `missing_fields` 并降级提示，绝不静默伪造通过。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence

from backend_core.analysis.fundamental_flags import (
    detect_cn_board,
    scan_notice_risks,
    strip_notice_stock_prefix,
)

# 各板块困境反转营收安全垫默认配置（在法定红线上留安全余量）
_BOARD_TURNAROUND_MIN_REV_YUAN: Dict[str, float] = {
    "MAIN": 4.0e8,
    "CYB": 1.5e8,
    "KCB": 1.5e8,
    "BJ": 0.8e8,
}

# 高风险公告关键词（一票否决）
HIGH_RISK_NOTICE_KEYWORDS = (
    "立案",
    "退市",
    "终止上市",
    "面值退市",
    "退市风险",
    "警示",
    "处罚",
    "违约",
    "冻结",
    "失信",
    "破产",
    "无法表示意见",
    "否定意见",
    "非标",
    "资金占用",
    "违规担保",
)

# 治理与审计变更敏感词（关注或剔除）
AUDIT_SWITCH_KEYWORDS = (
    "变更会计师事务所",
    "更换会计师事务所",
    "改聘会计师事务所",
    "变更审计机构",
    "更换审计",
    "解聘会计师事务所",
)

# 中度风险公告关键词
MEDIUM_RISK_NOTICE_KEYWORDS = (
    "减持",
    "清仓",
    "高管离职",
    "董事离职",
    "监事离职",
    "监管函",
    "关注函",
    "问询",
    "保留意见",
    "业绩快报修正",
    "内控",
    "跨界",
    "更名",
    "质押",
    "诉讼",
    "仲裁",
    "违规",
)

# 积极治理/反转加分公告关键词
POSITIVE_NOTICE_KEYWORDS = (
    "回购",
    "增持",
    "股权激励",
    "限制性股票",
    "员工持股",
    "剥离",
    "出售亏损",
    "聚焦主业",
    "扭亏",
    "预增",
    "业绩预增",
    "减亏",
)


def _to_float(v: Any) -> Optional[float]:
    try:
        if v is None or v == "":
            return None
        x = float(v)
        if x != x:  # NaN
            return None
        return x
    except (TypeError, ValueError):
        return None


def _is_st_name(name: Optional[str]) -> bool:
    u = str(name or "").upper()
    return ("ST" in u) or ("退" in u)


def _scan_notices(notices: Sequence[Dict[str, Any]]) -> Dict[str, List[Dict[str, str]]]:
    """复用统一防误杀公告扫描器（去简称前缀 + 单关键词精准豁免），同时识别审计变更与积极反转公告。"""
    high_risks: List[Dict[str, str]] = []
    audit_switches: List[Dict[str, str]] = []
    medium_risks: List[Dict[str, str]] = []
    positives: List[Dict[str, str]] = []
    seen_pos = set()
    seen_audit = set()

    # 1. 复用共享防误杀扫描器识别高危与中度风险（解决反向误杀与复合公告漏报）
    scanned = scan_notice_risks(notices or [], max_items=16)
    for item in scanned:
        sev = str(item.get("severity") or "").lower()
        etype = str(item.get("event_type") or "")
        entry = {
            "keyword": str(item.get("keyword") or ""),
            "title": str(item.get("title") or ""),
            "publish_date": str(item.get("publish_date") or ""),
        }
        if etype == "audit_change":
            body = strip_notice_stock_prefix(entry["title"])
            if any(k in body for k in AUDIT_SWITCH_KEYWORDS):
                seen_audit.add(entry["title"])
                audit_switches.append(entry)
                continue
        if sev == "high":
            high_risks.append(entry)
        elif sev == "medium":
            medium_risks.append(entry)

    # 2. 独立扫描审计变更精确词与积极反转加分公告
    for row in notices or []:
        title = str(row.get("notice_title") or row.get("title") or "").strip()
        if not title:
            continue
        body = strip_notice_stock_prefix(title)
        pdate = str(row.get("publish_date") or "")[:10]

        if title not in seen_audit:
            kw = next((k for k in AUDIT_SWITCH_KEYWORDS if k in body), None)
            if kw:
                seen_audit.add(title)
                audit_switches.append({"keyword": kw, "title": title, "publish_date": pdate})

        if title not in seen_pos:
            kw = next((k for k in POSITIVE_NOTICE_KEYWORDS if k in body), None)
            if kw:
                seen_pos.add(title)
                positives.append({"keyword": kw, "title": title, "publish_date": pdate})

    return {
        "high_risks": high_risks[:8],
        "audit_switches": audit_switches[:4],
        "medium_risks": medium_risks[:6],
        "positives": positives[:6],
    }


def _extract_profit_yoy(row: Dict[str, Any]) -> Optional[float]:
    for k in ("q_netprofit_yoy", "q_profit_yoy", "q_eps_yoy", "basic_eps_yoy"):
        val = _to_float(row.get(k))
        if val is not None:
            return val
    return None


def _extract_roe(row: Dict[str, Any]) -> Optional[float]:
    for k in ("roe", "roe_waa"):
        val = _to_float(row.get(k))
        if val is not None:
            return val
    return None


def evaluate_turnaround_fundamentals(
    *,
    name: str,
    code: str = "",
    fina_history: Optional[Sequence[Dict[str, Any]]] = None,
    notices: Optional[Sequence[Dict[str, Any]]] = None,
    extra_metrics: Optional[Dict[str, Any]] = None,
    cfg: Dict[str, Any],
) -> Dict[str, Any]:
    """执行第一层硬排雷 + 第二层基本面困境拐点评估。

    Args:
        name: 股票简称
        fina_history: 按报告期 **倒序**（最新在前）排列的 `stock_fina_indicator` 记录列表
        notices: 近期公告列表（含 `notice_title` / `publish_date`）
        extra_metrics: 可选扩展财务字典，支持键：
            - `deducted_revenue_yuan` / `annual_revenue_yuan`: 扣除后营收/年营收（元）
            - `gross_margins`: 按时间倒序的毛利率列表 `[最新%, 上季%, ...]`
            - `operating_cash_flow`: 最新年报/TTM 经营性现金流净额（元）
            - `negative_ocf_years`: 连续经营性现金流为负年数
            - `debt_ratio_pct`: 资产负债率（%）
            - `cash_to_assets`: 货币资金/总资产（0~1）
            - `interest_debt_to_assets`: 有息负债/总资产（0~1）
            - `goodwill_to_equity_pct`: 商誉/净资产（%）
            - `pledge_ratio_pct`: 大股东质押率（%）
            - `has_institutional_holder`: bool，是否仍有公募/社保/产业资本底仓
        cfg: 合并后的策略配置
    """
    veto_reasons: List[str] = []
    reasons: List[str] = []
    risk_notes: List[str] = []
    missing_fields: List[str] = []
    score = 0.0  # 基础分 0~35，供总分汇总

    # -------- 第一层：硬排雷 --------
    if cfg.get("exclude_st", True) and _is_st_name(name):
        veto_reasons.append(f"ST/退市风险股（{name}）")

    notice_scan = _scan_notices(notices or [])
    if cfg.get("reject_on_high_risk_notice", True) and notice_scan["high_risks"]:
        top = notice_scan["high_risks"][0]
        veto_reasons.append(f"高风险公告[{top['keyword']}]: {top['title'][:36]}")
    if cfg.get("reject_on_audit_switch_notice", True) and notice_scan["audit_switches"]:
        top = notice_scan["audit_switches"][0]
        veto_reasons.append(f"审计机构变更公告[{top['keyword']}]: {top['title'][:36]}")

    # 扩展字段排雷（有则严判，无则显式记录）
    ext = extra_metrics or {}

    if ext.get("is_non_standard_audit") is True:
        opinion = str(ext.get("audit_opinion") or "非标审计意见")
        veto_reasons.append(f"非标审计意见（{opinion[:30]}）")

    rev = _to_float(ext.get("deducted_revenue_yuan"))
    if rev is None:
        rev = _to_float(ext.get("annual_revenue_yuan"))
    if rev is not None:
        board = detect_cn_board(code) if code else "MAIN"
        board_rev_map = cfg.get("board_min_annual_revenue_yuan") or _BOARD_TURNAROUND_MIN_REV_YUAN
        cfg_min_rev = cfg.get("min_annual_revenue_yuan")
        if code and board in board_rev_map and (cfg_min_rev is None or float(cfg_min_rev) == 4e8):
            min_rev = float(board_rev_map[board])
        else:
            min_rev = float(cfg_min_rev if cfg_min_rev is not None else 4e8)
        if rev < min_rev:
            veto_reasons.append(f"营收逼近退市红线（{rev / 1e8:.2f}亿 < {min_rev / 1e8:.1f}亿）")
        else:
            score += 4.0
            reasons.append(f"营收规模安全（{rev / 1e8:.2f}亿）")
    else:
        missing_fields.append("annual_revenue_yuan")

    pledge = _to_float(ext.get("pledge_ratio_pct"))
    if pledge is not None:
        max_pledge = float(cfg.get("max_pledge_ratio_pct", 60.0))
        if pledge > max_pledge:
            veto_reasons.append(f"大股东质押率过高（{pledge:.1f}% > {max_pledge:.0f}%）")
        elif pledge <= 20.0:
            score += 2.0
    else:
        missing_fields.append("pledge_ratio_pct")

    gw = _to_float(ext.get("goodwill_to_equity_pct"))
    if gw is not None:
        max_gw = float(cfg.get("max_goodwill_equity_ratio_pct", 30.0))
        if gw > max_gw:
            veto_reasons.append(f"商誉占比过高（{gw:.1f}% > {max_gw:.0f}%）")
    else:
        missing_fields.append("goodwill_to_equity_pct")

    cash_r = _to_float(ext.get("cash_to_assets"))
    debt_r = _to_float(ext.get("interest_debt_to_assets"))
    if cash_r is not None and debt_r is not None:
        th = float(cfg.get("max_cash_debt_suspect_ratio", 0.25))
        if cash_r >= th and debt_r >= th:
            veto_reasons.append(f"疑似存贷双高（货币资金/总资产={cash_r:.2f}, 有息负债/总资产={debt_r:.2f}）")
    else:
        missing_fields.append("cash_debt_ratio")

    neg_ocf_years = ext.get("negative_ocf_years")
    if neg_ocf_years is not None and int(neg_ocf_years) >= 3:
        veto_reasons.append(f"经营性现金流连续{int(neg_ocf_years)}年为负")

    ocf = _to_float(ext.get("operating_cash_flow"))
    if ocf is not None:
        if ocf > 0:
            score += 6.0
            reasons.append("经营性现金流净额为正（具备熬冬余粮）")
        elif cfg.get("strict_reject_negative_ocf", False):
            veto_reasons.append("经营性现金流净额为负")
        elif cfg.get("require_positive_ocf_if_present", True):
            score -= 5.0
            risk_notes.append("经营性现金流净额为负")
    else:
        missing_fields.append("operating_cash_flow")

    debt_pct = _to_float(ext.get("debt_ratio_pct"))
    if debt_pct is not None:
        max_debt = float(cfg.get("max_debt_ratio_pct", 65.0))
        if debt_pct > max_debt:
            veto_reasons.append(f"资产负债率过高（{debt_pct:.1f}% > {max_debt:.0f}%）")
        else:
            score += 3.0
            reasons.append(f"资产负债率可控（{debt_pct:.1f}%）")
    else:
        missing_fields.append("debt_ratio_pct")

    gms = ext.get("gross_margins")
    if isinstance(gms, (list, tuple)) and len(gms) >= 1:
        gm0 = _to_float(gms[0])
        gm1 = _to_float(gms[1]) if len(gms) >= 2 else None
        if gm0 is not None:
            if gm0 < float(cfg.get("min_gross_margin_pct", 0.0)):
                veto_reasons.append(f"毛利率为负（{gm0:.1f}%）")
            elif gm1 is not None and gm0 > gm1:
                score += 6.0
                reasons.append(f"毛利率出现环比拐点（{gm1:.1f}% -> {gm0:.1f}%）")
            else:
                score += 2.0
    else:
        missing_fields.append("gross_margins")

    # -------- 第二层：本地财报增速与拐点（stock_fina_indicator） --------
    hist = list(fina_history or [])
    latest_fina = hist[0] if hist else None
    prev_fina = hist[1] if len(hist) >= 2 else None
    fina_summary: Dict[str, Any] = {}

    if latest_fina is None:
        missing_fields.append("stock_fina_indicator")
        if cfg.get("require_fina_record", False):
            veto_reasons.append("缺少财务指标记录")
    else:
        end_date = str(latest_fina.get("end_date") or "")
        s_yoy = _to_float(latest_fina.get("q_sales_yoy"))
        p_yoy = _extract_profit_yoy(latest_fina)
        roe = _extract_roe(latest_fina)
        prev_s_yoy = _to_float(prev_fina.get("q_sales_yoy")) if prev_fina else None
        prev_p_yoy = _extract_profit_yoy(prev_fina) if prev_fina else None

        fina_summary = {
            "end_date": end_date or None,
            "q_sales_yoy": round(s_yoy, 2) if s_yoy is not None else None,
            "q_profit_yoy": round(p_yoy, 2) if p_yoy is not None else None,
            "roe": round(roe, 2) if roe is not None else None,
            "prev_end_date": str(prev_fina.get("end_date") or "") or None if prev_fina else None,
            "prev_q_sales_yoy": round(prev_s_yoy, 2) if prev_s_yoy is not None else None,
            "prev_q_profit_yoy": round(prev_p_yoy, 2) if prev_p_yoy is not None else None,
        }

        # 营收稳定性与降幅收窄
        if s_yoy is not None:
            sales_floor = float(cfg.get("min_q_sales_yoy_floor", -35.0))
            if s_yoy < sales_floor:
                veto_reasons.append(f"单季营收深度崩塌（{s_yoy:.1f}% < {sales_floor:.0f}%）")
            elif s_yoy >= 0:
                score += 6.0
                reasons.append(f"单季营收企稳转正（{s_yoy:+.1f}%）")
            elif s_yoy > float(cfg.get("severe_sales_drop_yoy", -20.0)):
                score += 3.0
                reasons.append(f"单季营收降幅可控（{s_yoy:.1f}%）")
            else:
                risk_notes.append(f"单季营收下滑较深（{s_yoy:.1f}%）")

            if prev_s_yoy is not None and s_yoy > prev_s_yoy + 3.0:
                score += 4.0
                reasons.append(f"营收增速环比改善（{prev_s_yoy:+.1f}% -> {s_yoy:+.1f}%）")

        # 利润拐点（困境反转允许基数低或亏损收窄）
        if p_yoy is not None:
            if p_yoy >= 20.0:
                score += 5.0
                reasons.append(f"单季盈利已现拐点放量（{p_yoy:+.1f}%）")
            elif p_yoy >= 0:
                score += 3.0
                reasons.append(f"单季盈利同比转正（{p_yoy:+.1f}%）")
            elif prev_p_yoy is not None and p_yoy > prev_p_yoy + 10.0:
                score += 4.0
                reasons.append(f"盈利降幅显著收窄（{prev_p_yoy:+.1f}% -> {p_yoy:+.1f}%）")
            elif p_yoy <= -50.0:
                risk_notes.append(f"单季利润同比大幅下滑（{p_yoy:.1f}%）")

        # ROE
        if roe is not None:
            if roe >= 8.0:
                score += 3.0
                reasons.append(f"ROE 仍具造血韧性（{roe:.1f}%）")
            elif roe > 0:
                score += 1.5
            else:
                risk_notes.append(f"ROE 为负（{roe:.1f}%）")

    # 积极公告与中度风险公告打分
    if notice_scan["positives"]:
        bonus = min(6.0, 2.5 * len(notice_scan["positives"]))
        score += bonus
        kws = "/".join(dict.fromkeys(x["keyword"] for x in notice_scan["positives"]))
        reasons.append(f"积极资本运作公告（{kws}）")

    if notice_scan["medium_risks"]:
        penalty = min(8.0, 2.0 * len(notice_scan["medium_risks"]))
        score -= penalty
        kws = "/".join(dict.fromkeys(x["keyword"] for x in notice_scan["medium_risks"]))
        risk_notes.append(f"需人工核查公告（{kws}）")

    if ext.get("has_institutional_holder") is True:
        score += 3.0
        reasons.append("仍有机构/产业资本底仓")

    # 若扩展字段均缺失，对基础分数做归一化限幅，避免与全字段股票失真
    clamped_score = max(0.0, min(35.0, round(score, 2)))
    passed = len(veto_reasons) == 0

    return {
        "passed": passed,
        "score": clamped_score,
        "max_score": 35.0,
        "veto_reasons": veto_reasons,
        "reasons": reasons,
        "risk_notes": risk_notes,
        "missing_fields": missing_fields,
        "fina_summary": fina_summary or None,
        "notice_summary": {
            "high_risk_count": len(notice_scan["high_risks"]),
            "audit_switch_count": len(notice_scan["audit_switches"]),
            "medium_risk_count": len(notice_scan["medium_risks"]),
            "positive_count": len(notice_scan["positives"]),
            "positives": notice_scan["positives"][:3],
            "medium_risks": notice_scan["medium_risks"][:3],
        },
    }
