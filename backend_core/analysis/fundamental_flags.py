# -*- coding: utf-8 -*-
"""基本面与公告风险排雷标签（只读本地库，失败优雅降级）。"""

from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Sequence, Tuple

from sqlalchemy import text
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)


def norm_cn_stock_code(code: Any) -> str:
    s = str(code or "").strip()
    if s.isdigit() and len(s) <= 6:
        return s.zfill(6)
    return s


def cn_board_segment_of(code: Any) -> str:
    """A 股板块细分归类：MAIN / CYB / SZ_SME / KCB / BJ（兼容策略配置）。"""
    c = norm_cn_stock_code(code)
    if c.startswith(("688", "689")):
        return "KCB"
    if c.startswith(("300", "301", "302")):
        return "CYB"
    if c.startswith("002"):
        return "SZ_SME"
    if c.startswith(("8", "4", "920")):
        return "BJ"
    return "MAIN"


def detect_cn_board(code: Any) -> str:
    """退市与风控口径下的 A 股板块归类：MAIN / CYB / KCB / BJ / UNKNOWN。"""
    c = str(code or "").strip()
    if len(c) != 6 or not c.isdigit():
        return "UNKNOWN"
    if c.startswith(("688", "689")):
        return "KCB"
    if c.startswith(("300", "301", "302")):
        return "CYB"
    if c.startswith(("600", "601", "603", "605", "000", "001", "002", "003")):
        return "MAIN"
    if c.startswith(("8", "4", "920")):
        return "BJ"
    return "UNKNOWN"


_TITLE_PREFIX_RE = re.compile(r"^[^:：]{1,16}[:：]\s*")

# 高危事件规则：(event_type, keyword_label, pattern, hard_block_candidate)
_HIGH_RISK_RULES: Tuple[Tuple[str, str, re.Pattern[str], bool], ...] = (
    ("delist_terminate", "终止上市", re.compile(r"终止上市|面值退市"), True),
    ("delist_risk", "退市风险警示", re.compile(r"退市风险警示|退市风险|被实施.{0,6}警示|退市"), True),
    ("investigation", "立案", re.compile(r"立案调查|立案告知书|立案"), True),
    ("fund_occupation", "资金占用", re.compile(r"资金占用"), True),
    ("illegal_guarantee", "违规担保", re.compile(r"违规担保|担保.{0,6}(?:逾期|代偿)"), True),
    ("non_standard_audit", "无法表示意见", re.compile(r"无法表示意见|否定意见|非标准审计意见"), True),
    ("ic_non_standard", "内控非标", re.compile(r"(?:内控|内部控制).{0,12}(?:否定|无法表示|非标准|重大缺陷)"), True),
    ("bankruptcy_reorg", "破产重整", re.compile(r"破产|申请重整|受理重整|预重整|重整计划|重整"), False),
    ("penalty", "行政处罚", re.compile(r"行政处罚|处罚"), False),
    ("default", "违约", re.compile(r"违约"), False),
    ("freeze", "司法冻结", re.compile(r"司法冻结|银行账户.{0,6}冻结|轮候冻结|冻结"), False),
    ("dishonest", "失信", re.compile(r"失信"), False),
    ("trading_halt_check", "停牌核查", re.compile(r"停牌核查"), False),
    ("other_warning", "其他风险警示", re.compile(r"其他风险警示|风险警示"), False),
)

# 精准豁免正则（仅作用于对应的单个 event_type，绝不跳过整条复合公告）
_EXEMPT_FUND_OCC = re.compile(r"不存在.{0,12}(?:资金占用|违规担保)|已彻底解决.{0,8}资金占用")
_EXEMPT_DELIST_DONE = re.compile(r"(?:同意撤销|撤销).{0,8}(?:退市风险警示|其他风险警示|风险警示)")
_DELIST_STILL_ACTIVE = re.compile(r"继续.{0,2}实施|不予撤销|申请撤销")
_DELIST_HARD_ACTIVE = re.compile(r"继续.{0,2}实施|不予撤销")
_EXEMPT_FREEZE_ALL = re.compile(r"(?:全部解除|解除全部).{0,8}冻结")
_FREEZE_STILL_ACTIVE = re.compile(r"继续.{0,8}冻结|部分解除")
_EXEMPT_INVESTIGATION = re.compile(r"不予行政处罚|不予处罚|终止立案|立案.{0,8}结案")
_EXEMPT_REORG_DONE = re.compile(r"重整计划执行完毕|终结重整程序")
_EXEMPT_IC_CLEARED = re.compile(r"(?:非标准|否定意见|无法表示意见|重大缺陷).{0,10}(?:消除|影响已消除)")
_EXEMPT_LOSS = re.compile(r"扭亏|减亏|出售亏损|剥离亏损")

_MEDIUM_RISK_RULES: Tuple[Tuple[str, str, re.Pattern[str]], ...] = (
    ("audit_change", "变更审计", re.compile(r"会计师事务所|变更审计|更换审计|改聘|解聘会计师|解聘")),
    ("reduce_holding", "减持", re.compile(r"减持|清仓")),
    ("inquiry", "问询", re.compile(r"问询|监管函|关注函")),
    ("loss_warn", "预亏", re.compile(r"预亏|亏损|业绩快报修正|下滑")),
    ("pledge", "质押", re.compile(r"质押")),
    ("litigation", "诉讼", re.compile(r"诉讼|仲裁")),
    ("qualified_opinion", "保留意见", re.compile(r"(?<!无)保留意见")),
    ("exec_leave", "高管离职", re.compile(r"高管离职|董事离职|监事离职")),
    ("cross_border", "跨界更名", re.compile(r"跨界|更名")),
)

# 保留旧常量名以便向后兼容外部引用
_HIGH_RISK_KEYWORDS = (
    "立案",
    "退市",
    "警示",
    "处罚",
    "违约",
    "冻结",
    "失信",
    "破产",
    "重整",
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
    "跨界",
    "更名",
)


def strip_notice_stock_prefix(title: str) -> str:
    """剥离公告标题开头的股票简称前缀（如 'ST旭蓝:'、'*ST迪威：'），防止公司名干扰关键词匹配。"""
    s = str(title or "").strip()
    if not s:
        return ""
    cleaned = _TITLE_PREFIX_RE.sub("", s, count=1).strip()
    return cleaned or s


def _eval_high_rule_on_body(
    event_type: str,
    keyword: str,
    pattern: re.Pattern[str],
    hard_block: bool,
    body: str,
) -> Optional[Tuple[str, str, str, bool]]:
    """对单个高危规则评估正文，返回 (severity, event_type, keyword, hard_block) 或 None（未命中/已豁免）。"""
    if not pattern.search(body):
        return None

    if event_type in ("fund_occupation", "illegal_guarantee"):
        if _EXEMPT_FUND_OCC.search(body):
            return None
        return ("high", event_type, keyword, hard_block)

    if event_type in ("delist_risk", "other_warning"):
        if _EXEMPT_DELIST_DONE.search(body):
            if _DELIST_STILL_ACTIVE.search(body):
                # 申请撤销或继续(被)实施其他风险警示：保留风险但不直接当终止退市硬阻断（继续实施仍高危）
                if _DELIST_HARD_ACTIVE.search(body):
                    return ("high", "other_warning", "继续实施风险警示", False)
                return ("medium", "delist_apply_revoke", "申请撤销警示", False)
            return None
        if "申请撤销" in body and not _DELIST_HARD_ACTIVE.search(body):
            return ("medium", "delist_apply_revoke", "申请撤销警示", False)
        return ("high", event_type, keyword, hard_block)

    if event_type == "freeze":
        if _EXEMPT_FREEZE_ALL.search(body) and not _FREEZE_STILL_ACTIVE.search(body):
            return None
        if "部分解除" in body and "继续" not in body:
            return ("medium", "freeze_partial", "部分解除冻结", False)
        if "解除" in body and "继续" not in body and "司法冻结" not in body and "冻结" in body:
            return ("medium", "freeze_release", "解除冻结进展", False)
        return ("high", event_type, keyword, hard_block)

    if event_type in ("investigation", "penalty"):
        if _EXEMPT_INVESTIGATION.search(body):
            return None
        return ("high", event_type, keyword, hard_block)

    if event_type == "bankruptcy_reorg":
        if _EXEMPT_REORG_DONE.search(body):
            return None
        return ("high", event_type, keyword, hard_block)

    if event_type == "ic_non_standard":
        if _EXEMPT_IC_CLEARED.search(body):
            return None
        return ("high", event_type, keyword, hard_block)

    return ("high", event_type, keyword, hard_block)


def _f(v: Any) -> Optional[float]:
    try:
        if v is None or v == "":
            return None
        x = float(v)
        return x if x == x else None
    except (TypeError, ValueError):
        return None


def scan_notice_risks(notices: Sequence[Dict[str, Any]], *, max_items: int = 12) -> List[Dict[str, Any]]:
    """按标题关键词+单规则精准豁免扫描近期公告风险（纯函数，便于单测）。

    原则：
    1. 先剥离标题中的公司简称前缀。
    2. 豁免仅作用于单个事件类型，剩余规则继续检查（防止复合公告漏报）。
    3. 优先保留全部高危项，再填充中度项，默认最多返回 12 条。
    """
    high_risks: List[Dict[str, Any]] = []
    mid_risks: List[Dict[str, Any]] = []
    seen_titles = set()

    for row in notices or []:
        raw_title = str(row.get("notice_title") or row.get("title") or "").strip()
        if not raw_title or raw_title in seen_titles:
            continue
        seen_titles.add(raw_title)
        body = strip_notice_stock_prefix(raw_title)
        pdate = str(row.get("publish_date") or "")[:10]

        matched_high_entry: Optional[Tuple[str, str, str, bool]] = None
        downgraded_mid_entry: Optional[Tuple[str, str, str, bool]] = None

        for etype, kw, pat, hb in _HIGH_RISK_RULES:
            res = _eval_high_rule_on_body(etype, kw, pat, hb, body)
            if res is None:
                continue
            sev = res[0]
            if sev == "high":
                # 优先选择可硬阻断的高危项
                if matched_high_entry is None or (res[3] and not matched_high_entry[3]):
                    matched_high_entry = res
                if matched_high_entry[3]:
                    break
            elif sev == "medium" and downgraded_mid_entry is None:
                downgraded_mid_entry = res

        if matched_high_entry is not None:
            sev, etype, kw, hb = matched_high_entry
            high_risks.append(
                {
                    "severity": sev,
                    "event_type": etype,
                    "keyword": kw,
                    "hard_block_candidate": hb,
                    "title": raw_title,
                    "publish_date": pdate,
                }
            )
            continue

        if downgraded_mid_entry is not None:
            sev, etype, kw, hb = downgraded_mid_entry
            mid_risks.append(
                {
                    "severity": sev,
                    "event_type": etype,
                    "keyword": kw,
                    "hard_block_candidate": False,
                    "title": raw_title,
                    "publish_date": pdate,
                }
            )
            continue

        for etype, kw, pat in _MEDIUM_RISK_RULES:
            if not pat.search(body):
                continue
            if etype == "loss_warn" and _EXEMPT_LOSS.search(body):
                continue
            mid_risks.append(
                {
                    "severity": "medium",
                    "event_type": etype,
                    "keyword": kw,
                    "hard_block_candidate": False,
                    "title": raw_title,
                    "publish_date": pdate,
                }
            )
            break

    # 优先保留高危项，避免被中度项截断
    combined = high_risks + mid_risks
    return combined[: max(1, int(max_items))]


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


def parse_asof_date(asof: Optional[str]) -> Optional[datetime]:
    """兼容 YYYY-MM-DD 与 YYYYMMDD 的安全日期解析；无法解析返回 None。"""
    if not asof:
        return None
    s = str(asof).strip()
    digits = re.sub(r"\D", "", s)
    if len(digits) >= 8:
        try:
            return datetime.strptime(digits[:8], "%Y%m%d")
        except ValueError:
            return None
    return None


def compute_fundamental_flags(
    db: Session,
    *,
    code: str,
    name: str = "",
    market: str = "CN",
    asof: Optional[str] = None,
    notice_days: int = 30,
) -> Dict[str, Any]:
    """查询财务指标与近期公告，输出排雷标签（支持 asof 时点截断）。"""
    code_n = str(code or "").strip()
    is_hk = (market or "CN").upper() == "HK"
    fina_row: Optional[Dict[str, Any]] = None
    notice_rows: List[Dict[str, Any]] = []
    ref_dt = parse_asof_date(asof) or datetime.now()
    asof_ymd = ref_dt.strftime("%Y%m%d")
    asof_iso = ref_dt.strftime("%Y-%m-%d")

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
                      AND (
                        CASE
                          WHEN ann_date IS NOT NULL AND ann_date <> '' THEN ann_date
                          WHEN SUBSTRING(end_date, 5, 4) = '1231' THEN (CAST(SUBSTRING(end_date, 1, 4) AS INT) + 1)::TEXT || '0430'
                          WHEN SUBSTRING(end_date, 5, 4) = '0331' THEN SUBSTRING(end_date, 1, 4) || '0430'
                          WHEN SUBSTRING(end_date, 5, 4) = '0630' THEN SUBSTRING(end_date, 1, 4) || '0831'
                          WHEN SUBSTRING(end_date, 5, 4) = '0930' THEN SUBSTRING(end_date, 1, 4) || '1031'
                          ELSE end_date
                        END
                      ) <= :asof_ymd
                    ORDER BY end_date DESC
                    LIMIT 1
                    """
                ),
                {"code": code_n, "asof_ymd": asof_ymd},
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
        since = (ref_dt - timedelta(days=max(7, int(notice_days)))).strftime("%Y-%m-%d")
        rows = db.execute(
            text(
                """
                SELECT notice_title, notice_type, publish_date
                FROM stock_notice_report
                WHERE code = :code
                  AND SUBSTRING(CAST(publish_date AS TEXT), 1, 10) >= :since
                  AND SUBSTRING(CAST(publish_date AS TEXT), 1, 10) <= :asof_iso
                ORDER BY publish_date DESC
                LIMIT 60
                """
            ),
            {"code": code_n, "since": since, "asof_iso": asof_iso},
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
