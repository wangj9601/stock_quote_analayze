# -*- coding: utf-8 -*-
"""交易决策台：账本、预检、今日清单、硬规则、回填、告警与审计（不做自动下单）。"""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional, Sequence, Tuple

from sqlalchemy import desc, text
from sqlalchemy.orm import Session

from backend_api.models import (
    FormalTrade,
    TradeDeskAuditLog,
    TradeDeskCash,
    TradeDeskChecklist,
    TradeDeskChecklistItem,
    TradeDeskSettings,
    TradeObserveStock,
)
from backend_api.utils.industry_board_query import batch_industry_board_names_by_stock_codes
from backend_core.analysis.smc_events.storage import query_smc_events
from backend_core.market_review.compute import get_review_snapshot

logger = logging.getLogger(__name__)

DEFAULT_SETTINGS: Dict[str, Any] = {
    "max_position_pct": 0.20,
    "max_open_positions": 10,
    "max_industry_pct": 0.35,
    "daily_loss_alert_pct": 0.03,
    "shares_per_lot": 100,
    # 候选二次筛选（少而准）
    "filter_smc_grades": ["S", "A"],
    "filter_smc_sides": ["long"],
    "filter_smc_max": 12,
    "filter_min_abs_excess_pct": None,
    "filter_require_reinforce": True,
    "filter_include_orphan_observe": False,
    "filter_include_orphan_startup": False,
    "filter_startup_stances": ["启动", "跟踪", "可跟踪"],
}

HOLD_TEMPLATE = {
    "title": "持有/退出检查",
    "checks": [
        "收盘是否仍在观察价区内或上方（做多）/下方（做空观察）",
        "交易级结构是否被反向 CHOCH 破坏",
        "是否触及时间止损（如持有超过计划交易日）",
        "复盘情绪/季节是否切换为不宜进攻",
    ],
}

HARD_RULES_CATALOG: List[Dict[str, str]] = [
    {"key": "limit_up_unbuyable", "text": "涨停可能买不到，竞价与排板风险需人工确认"},
    {"key": "t_plus_1", "text": "A 股 T+1：当日买入一般不可当日卖出"},
    {"key": "suspended", "text": "停牌标的无法成交，请确认交易状态"},
    {"key": "one_word_board", "text": "一字板流动性差，滑点与无法成交风险高"},
    {"key": "st_risk", "text": "名称含 ST/退 时风险提示加重，默认建议回避"},
    {"key": "auction_abnormal", "text": "竞价异常波动时，开盘价可能大幅偏离计划价区"},
]


def _as_date(raw: Optional[str]) -> date:
    if not raw:
        return date.today()
    s = str(raw).strip()[:10]
    return date.fromisoformat(s)


def _f(v: Any, default: float = 0.0) -> float:
    try:
        if v is None or v == "":
            return default
        return float(v)
    except (TypeError, ValueError):
        return default


def write_audit(
    db: Session,
    *,
    user_id: int,
    action: str,
    entity_type: str,
    entity_id: Optional[int] = None,
    trade_date: Optional[date] = None,
    detail: Optional[Dict[str, Any]] = None,
) -> None:
    db.add(
        TradeDeskAuditLog(
            user_id=user_id,
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            trade_date=trade_date,
            detail_json=detail or {},
            created_at=datetime.now(),
        )
    )


def get_settings(db: Session, user_id: int) -> Dict[str, Any]:
    row = db.query(TradeDeskSettings).filter(TradeDeskSettings.user_id == user_id).first()
    merged = dict(DEFAULT_SETTINGS)
    if row and isinstance(row.settings_json, dict):
        merged.update({k: v for k, v in row.settings_json.items() if v is not None})
    return merged


def save_settings(db: Session, user_id: int, patch: Dict[str, Any]) -> Dict[str, Any]:
    row = db.query(TradeDeskSettings).filter(TradeDeskSettings.user_id == user_id).first()
    cur = dict(DEFAULT_SETTINGS)
    if row and isinstance(row.settings_json, dict):
        cur.update(row.settings_json)
    for k in DEFAULT_SETTINGS:
        if k in patch and patch[k] is not None:
            cur[k] = patch[k]
    if not row:
        row = TradeDeskSettings(user_id=user_id, settings_json=cur, updated_at=datetime.now())
        db.add(row)
    else:
        row.settings_json = cur
        row.updated_at = datetime.now()
    write_audit(db, user_id=user_id, action="settings_save", entity_type="settings", detail=cur)
    db.commit()
    return cur


def get_cash(db: Session, user_id: int) -> Dict[str, Any]:
    row = db.query(TradeDeskCash).filter(TradeDeskCash.user_id == user_id).first()
    if not row:
        return {"cash_amount": 0.0, "notes": None, "updated_at": None}
    return {
        "cash_amount": float(row.cash_amount or 0),
        "notes": row.notes,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


def save_cash(db: Session, user_id: int, cash_amount: float, notes: Optional[str] = None) -> Dict[str, Any]:
    row = db.query(TradeDeskCash).filter(TradeDeskCash.user_id == user_id).first()
    if not row:
        row = TradeDeskCash(
            user_id=user_id,
            cash_amount=float(cash_amount),
            notes=notes,
            updated_at=datetime.now(),
        )
        db.add(row)
    else:
        row.cash_amount = float(cash_amount)
        if notes is not None:
            row.notes = notes
        row.updated_at = datetime.now()
    write_audit(
        db,
        user_id=user_id,
        action="cash_save",
        entity_type="cash",
        detail={"cash_amount": float(cash_amount)},
    )
    db.commit()
    return get_cash(db, user_id)


def _last_closes(db: Session, codes: Sequence[str]) -> Dict[str, float]:
    codes = [str(c).strip() for c in codes if str(c).strip()]
    if not codes:
        return {}
    # 取每只最新收盘
    rows = db.execute(
        text(
            """
            SELECT DISTINCT ON (code) code, close
            FROM historical_quotes
            WHERE code IN :codes
              AND close IS NOT NULL
            ORDER BY code, date DESC
            """
        ).bindparams(),
        {"codes": tuple(codes)},
    ).fetchall()
    # SQLAlchemy expanding for IN — use simpler loop if bind fails
    out: Dict[str, float] = {}
    try:
        stmt = text(
            """
            SELECT code, close FROM (
              SELECT code, close,
                     ROW_NUMBER() OVER (PARTITION BY code ORDER BY date DESC) AS rn
              FROM historical_quotes
              WHERE code = ANY(:codes) AND close IS NOT NULL
            ) t WHERE rn = 1
            """
        )
        rows = db.execute(stmt, {"codes": list(codes)}).fetchall()
        for r in rows:
            out[str(r[0])] = float(r[1])
    except Exception:
        for code in codes:
            r = db.execute(
                text(
                    """
                    SELECT close FROM historical_quotes
                    WHERE code = :c AND close IS NOT NULL
                    ORDER BY date DESC LIMIT 1
                    """
                ),
                {"c": code},
            ).first()
            if r and r[0] is not None:
                out[code] = float(r[0])
    return out


def list_open_positions(db: Session, user_id: int) -> List[Dict[str, Any]]:
    rows = (
        db.query(FormalTrade)
        .filter(FormalTrade.user_id == user_id, FormalTrade.status == "open")
        .order_by(desc(FormalTrade.entry_at))
        .all()
    )
    codes = [r.code for r in rows]
    closes = _last_closes(db, codes)
    ind_map = batch_industry_board_names_by_stock_codes(db, codes) if codes else {}
    settings = get_settings(db, user_id)
    spl = int(settings.get("shares_per_lot") or 100)
    items: List[Dict[str, Any]] = []
    for r in rows:
        px = closes.get(r.code)
        if px is None:
            px = float(r.entry_price or 0)
        lots = int(r.position_lots or 0)
        mv = lots * spl * float(px)
        cost = lots * spl * float(r.entry_price or 0)
        ind = ind_map.get(r.code) or ""
        industry = ind.split(",")[0].strip() if ind else None
        items.append(
            {
                "formal_trade_id": r.id,
                "market": r.market or "CN",
                "code": r.code,
                "name": r.name,
                "source": r.source,
                "entry_price": float(r.entry_price),
                "position_lots": lots,
                "last_price": px,
                "market_value": round(mv, 2),
                "cost_value": round(cost, 2),
                "unrealized_pnl": round(mv - cost, 2),
                "industry_name": industry,
                "entry_at": r.entry_at.isoformat() if r.entry_at else None,
            }
        )
    return items


def portfolio_snapshot(db: Session, user_id: int) -> Dict[str, Any]:
    cash = get_cash(db, user_id)
    positions = list_open_positions(db, user_id)
    pos_mv = sum(_f(p.get("market_value")) for p in positions)
    equity = _f(cash.get("cash_amount")) + pos_mv
    by_ind: Dict[str, float] = {}
    for p in positions:
        ind = p.get("industry_name") or "行业未知"
        by_ind[ind] = by_ind.get(ind, 0.0) + _f(p.get("market_value"))
    industry_weights = [
        {
            "industry_name": k,
            "market_value": round(v, 2),
            "weight": round(v / equity, 4) if equity > 0 else 0.0,
        }
        for k, v in sorted(by_ind.items(), key=lambda x: -x[1])
    ]
    return {
        "cash": cash,
        "positions": positions,
        "position_count": len(positions),
        "positions_market_value": round(pos_mv, 2),
        "equity": round(equity, 2),
        "industry_weights": industry_weights,
        "settings": get_settings(db, user_id),
        "disclaimer": "正式持仓来自 FormalTrade；现金为手录。不自动下单。",
    }


def hard_rules_for_code(code: str, name: Optional[str]) -> List[Dict[str, str]]:
    rules = list(HARD_RULES_CATALOG)
    nm = str(name or "")
    if "ST" in nm.upper() or "退" in nm:
        return rules
    # 非 ST 也返回通用规则，前端全展示
    return rules


def precheck_open(
    db: Session,
    user_id: int,
    *,
    code: str,
    industry_name: Optional[str],
    suggested_lots: Optional[int],
    last_price: Optional[float],
) -> Dict[str, Any]:
    settings = get_settings(db, user_id)
    snap = portfolio_snapshot(db, user_id)
    equity = _f(snap.get("equity"))
    spl = int(settings.get("shares_per_lot") or 100)
    lots = int(suggested_lots or 0)
    px = _f(last_price)
    add_mv = lots * spl * px if lots > 0 and px > 0 else 0.0
    reasons: List[str] = []
    ok = True

    if snap["position_count"] >= int(settings.get("max_open_positions") or 10):
        # 若已持有该票则允许加仓检查另算；新开仓算超限
        held = any(p["code"] == code for p in snap["positions"])
        if not held:
            ok = False
            reasons.append(
                f"同时持仓将超过上限 {settings.get('max_open_positions')}（当前 {snap['position_count']}）"
            )

    if equity > 0 and add_mv > 0:
        pct = add_mv / equity
        if pct > float(settings.get("max_position_pct") or 0.2):
            ok = False
            reasons.append(
                f"单票市值约占权益 {pct:.1%}，超过上限 {float(settings.get('max_position_pct')):.0%}"
            )

    if equity > 0 and industry_name:
        cur = 0.0
        for w in snap.get("industry_weights") or []:
            if w.get("industry_name") == industry_name:
                cur = _f(w.get("market_value"))
                break
        ind_pct = (cur + add_mv) / equity
        if ind_pct > float(settings.get("max_industry_pct") or 0.35):
            ok = False
            reasons.append(
                f"行业「{industry_name}」合计将占权益 {ind_pct:.1%}，超过上限 {float(settings.get('max_industry_pct')):.0%}"
            )
    elif not industry_name:
        reasons.append("行业未知：已跳过行业集中度检查")

    # 浮亏预警（提示，不单独否决）
    total_unreal = sum(_f(p.get("unrealized_pnl")) for p in snap["positions"])
    loss_th = float(settings.get("daily_loss_alert_pct") or 0.03)
    if equity > 0 and total_unreal < 0 and abs(total_unreal) / equity >= loss_th:
        reasons.append(
            f"组合浮亏约 {abs(total_unreal) / equity:.1%}，已达预警阈值 {loss_th:.0%}（仍可人工确认）"
        )

    return {
        "ok": ok,
        "verdict": "pass" if ok else "reject_suggest",
        "reasons": reasons,
        "equity": equity,
        "add_market_value": round(add_mv, 2),
        "settings_used": {
            "max_position_pct": settings.get("max_position_pct"),
            "max_open_positions": settings.get("max_open_positions"),
            "max_industry_pct": settings.get("max_industry_pct"),
            "daily_loss_alert_pct": settings.get("daily_loss_alert_pct"),
        },
    }


def _merge_candidate(
    bag: Dict[str, Dict[str, Any]],
    *,
    code: str,
    name: Optional[str],
    market: str,
    source: str,
    side: str = "long",
    item_kind: str = "candidate",
    extra: Optional[Dict[str, Any]] = None,
) -> None:
    key = f"{market}|{code}"
    row = bag.get(key)
    if not row:
        row = {
            "market": market,
            "code": code,
            "name": name,
            "side": side,
            "item_kind": item_kind,
            "sources": [],
            "extra": {},
        }
        bag[key] = row
    if name and not row.get("name"):
        row["name"] = name
    if source not in row["sources"]:
        row["sources"].append(source)
    if extra:
        row["extra"].update(extra)
        for k in (
            "trade_grade",
            "event_key",
            "zone_label",
            "zone_low",
            "zone_high",
            "trade_hint",
            "formal_trade_id",
            "excess_pct",
            "startup_stance",
        ):
            if k in extra and extra[k] is not None:
                row[k] = extra[k]


def _source_flags(sources: Sequence[str]) -> Dict[str, bool]:
    srcs = list(sources or [])
    return {
        "smc": "smc_trade_grade" in srcs,
        "observe": any(str(s).startswith("observe:") for s in srcs),
        "startup": "review_startup" in srcs,
        "hold": "position_hold" in srcs,
    }


def _is_reinforced(sources: Sequence[str]) -> bool:
    f = _source_flags(sources)
    return f["smc"] and (f["observe"] or f["startup"])


def collect_candidates(
    db: Session,
    user_id: int,
    trade_date: date,
    settings: Optional[Dict[str, Any]] = None,
) -> List[Dict[str, Any]]:
    cfg = dict(DEFAULT_SETTINGS)
    if settings:
        cfg.update({k: v for k, v in settings.items() if v is not None})

    grades = {str(g).upper() for g in (cfg.get("filter_smc_grades") or ["S", "A"])}
    # S 级为 A 级的扫单反转共振增强版，旧配置只勾 A 时自动兼容放行 S
    if "A" in grades:
        grades.add("S")
    sides = {str(s).lower() for s in (cfg.get("filter_smc_sides") or ["long"])}
    smc_max = int(cfg.get("filter_smc_max") or 12)
    min_ex = cfg.get("filter_min_abs_excess_pct")
    require_rf = bool(cfg.get("filter_require_reinforce", True))
    orphan_obs = bool(cfg.get("filter_include_orphan_observe", False))
    orphan_st = bool(cfg.get("filter_include_orphan_startup", False))
    stances = {str(s).strip() for s in (cfg.get("filter_startup_stances") or ["启动", "跟踪", "可跟踪"])}

    bag: Dict[str, Dict[str, Any]] = {}
    td = trade_date.isoformat()

    # 1) 交易级 SMC（先多取，再按等级/方向/超额裁剪）
    try:
        smc = query_smc_events(
            db,
            trade_date=td,
            trade_grade=True,
            exclude_st=True,
            market_type="CN",
            period="daily",
            page=1,
            page_size=200,
            sort_by="excess_pct",
            sort_order="desc",
            min_abs_excess_pct=float(min_ex) if min_ex is not None else None,
        )
        for it in smc.get("items") or []:
            grade = str(it.get("trade_grade") or "").upper()
            if grades and grade not in grades:
                continue
            side = (
                "long"
                if it.get("trade_side") == "long" or it.get("direction") == "bullish"
                else "short"
            )
            if sides and side not in sides:
                continue
            code = str(it.get("code") or "").strip()
            if not code:
                continue
            _merge_candidate(
                bag,
                code=code,
                name=it.get("name"),
                market="CN",
                source="smc_trade_grade",
                side=side,
                extra={
                    "trade_grade": grade or it.get("trade_grade"),
                    "event_key": it.get("event_key"),
                    "zone_label": it.get("trade_zone_label"),
                    "zone_low": it.get("trade_zone_low"),
                    "zone_high": it.get("trade_zone_high"),
                    "trade_hint": it.get("trade_hint"),
                    "excess_pct": it.get("excess_pct"),
                },
            )
    except Exception as exc:
        logger.warning("trade desk smc collect failed: %s", exc)

    # 1.5) SMC 独立策略正式买点（smc_signal_trace，与 URT/CSB/SBBR 平级参与多策略共振）
    try:
        from backend_core.strategies.smc.config import SMCConfigManager
        from backend_core.strategies.smc.signal_storage import load_traces

        smc_cm = SMCConfigManager()
        smc_cfg_row = smc_cm.get_default_config_row(db)
        if smc_cfg_row is not None:
            smc_cfg = smc_cm.merge_config(smc_cfg_row.config_params)
            smc_min_score = float(smc_cfg.get("min_score") or 70.0)
            smc_buys = load_traces(
                db,
                trade_date=td,
                config_id=int(smc_cfg_row.id),
                entry_only=True,
                min_score=smc_min_score,
                limit=50,
            )
            for it in smc_buys:
                if sides and "long" not in sides:
                    continue
                code = str(it.get("code") or "").strip()
                if not code:
                    continue
                _merge_candidate(
                    bag,
                    code=code,
                    name=it.get("name"),
                    market="CN",
                    source="smc_strategy",
                    side="long",
                    extra={
                        "trade_grade": it.get("trade_grade") or "A",
                        "event_key": it.get("signal_type"),
                        "zone_label": it.get("signal_type_label"),
                        "zone_low": it.get("zone_low"),
                        "zone_high": it.get("zone_high"),
                        "trade_hint": (
                            f"SMC策略买点 {it.get('signal_type_label') or it.get('signal_type')} "
                            f"得分 {it.get('score')} | SL {it.get('stop_loss')} | TP2 {it.get('tp2')} ({it.get('rr_tp2')}R)"
                        ),
                    },
                )
    except Exception as exc:
        logger.debug("trade desk smc_strategy collect skipped: %s", exc)

    # 2) 观察仓（默认可与 SMC 共振；是否保留孤岛由设置决定）
    observes = (
        db.query(TradeObserveStock)
        .filter(TradeObserveStock.user_id == user_id, TradeObserveStock.market == "CN")
        .all()
    )
    for o in observes:
        _merge_candidate(
            bag,
            code=o.code,
            name=o.name,
            market=o.market or "CN",
            source=f"observe:{o.source}",
        )

    # 3) 复盘启动观察
    try:
        snap = get_review_snapshot(db, td)
        startup = ((snap or {}).get("mainline_json") or {}).get("stock_startup") or {}
        for r in startup.get("rows") or []:
            stance = str(r.get("stance") or "").strip()
            if stances and stance and stance not in stances:
                continue
            if stances and not stance:
                continue
            code = str(r.get("code") or "").strip()
            if not code:
                continue
            _merge_candidate(
                bag,
                code=code,
                name=r.get("name"),
                market="CN",
                source="review_startup",
                extra={"startup_stance": stance, "startup_reason": r.get("reason")},
            )
    except Exception as exc:
        logger.warning("trade desk startup collect failed: %s", exc)

    # 4) 持仓退出提醒（始终保留）
    for p in list_open_positions(db, user_id):
        _merge_candidate(
            bag,
            code=p["code"],
            name=p.get("name"),
            market=p.get("market") or "CN",
            source="position_hold",
            item_kind="hold_review",
            extra={"formal_trade_id": p.get("formal_trade_id")},
        )

    # 二次筛选：孤岛 / 共振 / 上限
    filtered: List[Dict[str, Any]] = []
    for v in bag.values():
        kind = v.get("item_kind") or "candidate"
        srcs = v.get("sources") or []
        flags = _source_flags(srcs)
        if kind == "hold_review" or flags["hold"]:
            filtered.append(v)
            continue
        if flags["smc"]:
            if require_rf and not (flags["observe"] or flags["startup"]):
                continue
            filtered.append(v)
            continue
        # 非 SMC：按是否允许孤岛
        if flags["observe"] and not flags["startup"] and not orphan_obs:
            continue
        if flags["startup"] and not flags["observe"] and not orphan_st:
            continue
        if flags["observe"] or flags["startup"]:
            if orphan_obs or orphan_st:
                filtered.append(v)
    bag_list = filtered

    codes = [v["code"] for v in bag_list]
    ind_map = batch_industry_board_names_by_stock_codes(db, codes) if codes else {}
    closes = _last_closes(db, codes)
    out: List[Dict[str, Any]] = []
    for v in bag_list:
        ind_raw = ind_map.get(v["code"]) or ""
        industry = ind_raw.split(",")[0].strip() if ind_raw else None
        v["industry_name"] = industry
        v["industry_unknown"] = not bool(industry)
        v["last_price"] = closes.get(v["code"])
        v["hard_rules"] = hard_rules_for_code(v["code"], v.get("name"))
        v["hold_template"] = dict(HOLD_TEMPLATE)
        v["reinforced"] = _is_reinforced(v.get("sources") or [])
        out.append(v)

    def _abs_ex(x: Dict[str, Any]) -> float:
        try:
            return abs(float(x.get("excess_pct") or 0))
        except (TypeError, ValueError):
            return 0.0

    def _rank(x: Dict[str, Any]) -> Tuple:
        from backend_core.analysis.smc_events.trade_grade import grade_rank

        is_hold = (x.get("item_kind") == "hold_review") or ("position_hold" in (x.get("sources") or []))
        g_rank = grade_rank(x.get("trade_grade"))
        # 持仓提醒最后；共振优先；等级（S > A > B > C）；超额
        return (
            1 if is_hold else 0,
            0 if x.get("reinforced") else 1,
            0 if "smc_trade_grade" in (x.get("sources") or []) else 1,
            g_rank,
            -_abs_ex(x),
            x.get("code") or "",
        )

    out.sort(key=_rank)

    # 非持仓候选截断到 filter_smc_max
    def _is_hold(x: Dict[str, Any]) -> bool:
        return (x.get("item_kind") == "hold_review") or (
            "position_hold" in (x.get("sources") or [])
        )

    holds = [x for x in out if _is_hold(x)]
    cands = [x for x in out if not _is_hold(x)]
    if smc_max > 0 and len(cands) > smc_max:
        cands = cands[:smc_max]
    return cands + holds


def _suggest_lots(equity: float, price: Optional[float], settings: Dict[str, Any]) -> Optional[int]:
    if not price or price <= 0 or equity <= 0:
        return None
    spl = int(settings.get("shares_per_lot") or 100)
    budget = equity * float(settings.get("max_position_pct") or 0.2) * 0.8
    lots = int(budget // (price * spl))
    return max(0, lots)


def build_or_refresh_checklist(
    db: Session,
    user_id: int,
    trade_date: date,
    *,
    refresh: bool = False,
) -> Dict[str, Any]:
    row = (
        db.query(TradeDeskChecklist)
        .filter(
            TradeDeskChecklist.user_id == user_id,
            TradeDeskChecklist.trade_date == trade_date,
        )
        .first()
    )
    if row and not refresh:
        return serialize_checklist(db, row)

    settings = get_settings(db, user_id)
    snap = portfolio_snapshot(db, user_id)
    candidates = collect_candidates(db, user_id, trade_date, settings=settings)

    if not row:
        row = TradeDeskChecklist(
            user_id=user_id,
            trade_date=trade_date,
            status="draft",
            created_at=datetime.now(),
            updated_at=datetime.now(),
        )
        db.add(row)
        db.flush()
    else:
        db.query(TradeDeskChecklistItem).filter(
            TradeDeskChecklistItem.checklist_id == row.id
        ).delete()
        row.status = "draft"
        row.updated_at = datetime.now()

    items_out: List[TradeDeskChecklistItem] = []
    for i, c in enumerate(candidates):
        lots = _suggest_lots(_f(snap.get("equity")), c.get("last_price"), settings)
        pre = precheck_open(
            db,
            user_id,
            code=c["code"],
            industry_name=c.get("industry_name"),
            suggested_lots=lots,
            last_price=c.get("last_price"),
        )
        item = TradeDeskChecklistItem(
            checklist_id=row.id,
            market=c.get("market") or "CN",
            code=c["code"],
            name=c.get("name"),
            side=c.get("side") or "long",
            item_kind=c.get("item_kind") or "candidate",
            sources_json=c.get("sources") or [],
            trade_grade=c.get("trade_grade"),
            event_key=c.get("event_key"),
            zone_label=c.get("zone_label"),
            zone_low=c.get("zone_low"),
            zone_high=c.get("zone_high"),
            trade_hint=c.get("trade_hint"),
            industry_name=c.get("industry_name"),
            suggested_lots=lots,
            status="candidate",
            precheck_json=pre,
            hard_rules_json=c.get("hard_rules") or [],
            hold_template_json=c.get("hold_template") or HOLD_TEMPLATE,
            sort_order=i,
            created_at=datetime.now(),
            updated_at=datetime.now(),
        )
        db.add(item)
        items_out.append(item)

    reinforced_n = sum(1 for c in candidates if c.get("reinforced"))
    row.summary_json = {
        "candidate_count": len(candidates),
        "reinforced_count": reinforced_n,
        "equity": snap.get("equity"),
        "position_count": snap.get("position_count"),
        "refreshed_at": datetime.now().isoformat(),
        "filters": {
            "smc_grades": settings.get("filter_smc_grades"),
            "smc_sides": settings.get("filter_smc_sides"),
            "smc_max": settings.get("filter_smc_max"),
            "require_reinforce": settings.get("filter_require_reinforce"),
            "orphan_observe": settings.get("filter_include_orphan_observe"),
            "orphan_startup": settings.get("filter_include_orphan_startup"),
        },
    }
    write_audit(
        db,
        user_id=user_id,
        action="checklist_refresh" if refresh or True else "checklist_build",
        entity_type="checklist",
        entity_id=row.id,
        trade_date=trade_date,
        detail={"count": len(candidates)},
    )
    db.commit()
    db.refresh(row)
    return serialize_checklist(db, row)


def serialize_item(it: TradeDeskChecklistItem) -> Dict[str, Any]:
    sources = it.sources_json or []
    return {
        "id": it.id,
        "market": it.market,
        "code": it.code,
        "name": it.name,
        "side": it.side,
        "item_kind": it.item_kind,
        "sources": sources,
        "reinforced": _is_reinforced(sources),
        "trade_grade": it.trade_grade,
        "event_key": it.event_key,
        "zone_label": it.zone_label,
        "zone_low": it.zone_low,
        "zone_high": it.zone_high,
        "trade_hint": it.trade_hint,
        "industry_name": it.industry_name,
        "suggested_lots": it.suggested_lots,
        "status": it.status,
        "precheck": it.precheck_json or {},
        "hard_rules": it.hard_rules_json or [],
        "hold_template": it.hold_template_json or HOLD_TEMPLATE,
        "fill": it.fill_json,
        "confirm_note": it.confirm_note,
        "confirmed_at": it.confirmed_at.isoformat() if it.confirmed_at else None,
        "sort_order": it.sort_order,
    }


def serialize_checklist(db: Session, row: TradeDeskChecklist) -> Dict[str, Any]:
    items = (
        db.query(TradeDeskChecklistItem)
        .filter(TradeDeskChecklistItem.checklist_id == row.id)
        .order_by(TradeDeskChecklistItem.sort_order.asc(), TradeDeskChecklistItem.id.asc())
        .all()
    )
    return {
        "id": row.id,
        "trade_date": row.trade_date.isoformat(),
        "status": row.status,
        "summary": row.summary_json or {},
        "items": [serialize_item(it) for it in items],
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        "no_auto_order": True,
        "disclaimer": "清单仅供人工决策与券商端下单对照，系统不自动下单。",
    }


def get_checklist(db: Session, user_id: int, trade_date: date) -> Optional[Dict[str, Any]]:
    row = (
        db.query(TradeDeskChecklist)
        .filter(
            TradeDeskChecklist.user_id == user_id,
            TradeDeskChecklist.trade_date == trade_date,
        )
        .first()
    )
    if not row:
        return None
    return serialize_checklist(db, row)


def confirm_item(
    db: Session,
    user_id: int,
    item_id: int,
    *,
    note: Optional[str] = None,
    force: bool = False,
) -> Dict[str, Any]:
    it = (
        db.query(TradeDeskChecklistItem)
        .join(TradeDeskChecklist)
        .filter(
            TradeDeskChecklistItem.id == item_id,
            TradeDeskChecklist.user_id == user_id,
        )
        .first()
    )
    if not it:
        raise ValueError("清单项不存在")
    pre = it.precheck_json if isinstance(it.precheck_json, dict) else {}
    if not pre.get("ok") and not force and not (note and str(note).strip()):
        raise ValueError("预检未通过：请填写确认备注，或 force=true")
    it.status = "confirmed"
    it.confirm_note = note
    it.confirmed_at = datetime.now()
    it.updated_at = datetime.now()
    write_audit(
        db,
        user_id=user_id,
        action="item_confirm",
        entity_type="checklist_item",
        entity_id=it.id,
        trade_date=it.checklist.trade_date if it.checklist else None,
        detail={"note": note, "force": force, "precheck_ok": pre.get("ok")},
    )
    db.commit()
    return serialize_item(it)


def mark_ordered(db: Session, user_id: int, item_id: int) -> Dict[str, Any]:
    it = (
        db.query(TradeDeskChecklistItem)
        .join(TradeDeskChecklist)
        .filter(
            TradeDeskChecklistItem.id == item_id,
            TradeDeskChecklist.user_id == user_id,
        )
        .first()
    )
    if not it:
        raise ValueError("清单项不存在")
    it.status = "ordered"
    it.updated_at = datetime.now()
    write_audit(
        db,
        user_id=user_id,
        action="item_ordered_manual",
        entity_type="checklist_item",
        entity_id=it.id,
        trade_date=it.checklist.trade_date if it.checklist else None,
        detail={"note": "人工勾选已在券商下单"},
    )
    db.commit()
    return serialize_item(it)


def fill_item(
    db: Session,
    user_id: int,
    item_id: int,
    *,
    fill_price: float,
    fill_lots: int,
    fill_note: Optional[str] = None,
) -> Dict[str, Any]:
    it = (
        db.query(TradeDeskChecklistItem)
        .join(TradeDeskChecklist)
        .filter(
            TradeDeskChecklistItem.id == item_id,
            TradeDeskChecklist.user_id == user_id,
        )
        .first()
    )
    if not it:
        raise ValueError("清单项不存在")
    zone_low = it.zone_low
    zone_high = it.zone_high
    in_zone = None
    if zone_low is not None and zone_high is not None:
        in_zone = float(zone_low) <= float(fill_price) <= float(zone_high)
    mid = None
    slip = None
    if zone_low is not None and zone_high is not None:
        mid = (float(zone_low) + float(zone_high)) / 2.0
        if mid:
            slip = (float(fill_price) - mid) / mid
    fill = {
        "fill_price": float(fill_price),
        "fill_lots": int(fill_lots),
        "fill_note": fill_note,
        "filled_at": datetime.now().isoformat(),
        "in_zone": in_zone,
        "slippage_vs_zone_mid": round(slip, 4) if slip is not None else None,
    }
    it.fill_json = fill
    it.status = "filled"
    it.updated_at = datetime.now()
    write_audit(
        db,
        user_id=user_id,
        action="item_fill",
        entity_type="checklist_item",
        entity_id=it.id,
        trade_date=it.checklist.trade_date if it.checklist else None,
        detail=fill,
    )
    db.commit()
    return serialize_item(it)


def export_markdown(db: Session, user_id: int, trade_date: date) -> str:
    data = get_checklist(db, user_id, trade_date) or build_or_refresh_checklist(
        db, user_id, trade_date, refresh=False
    )
    lines = [
        f"# 交易决策清单 {data.get('trade_date')}",
        "",
        "> 系统不自动下单。请在券商客户端人工执行后回填。",
        "",
        f"- 清单状态：{data.get('status')}",
        f"- 候选数：{(data.get('summary') or {}).get('candidate_count')}",
        f"- 权益参考：{(data.get('summary') or {}).get('equity')}",
        "",
        "| 代码 | 名称 | 方向 | 等级 | 价区 | 预检 | 状态 | 来源 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for it in data.get("items") or []:
        zone = ""
        if it.get("zone_low") is not None:
            zone = f"{it.get('zone_label') or ''}[{it.get('zone_low')}-{it.get('zone_high')}]"
        pre = it.get("precheck") or {}
        verdict = "通过" if pre.get("ok") else "建议否决"
        sources = ",".join(it.get("sources") or [])
        lines.append(
            f"| {it.get('code')} | {it.get('name') or ''} | {it.get('side')} | "
            f"{it.get('trade_grade') or ''} | {zone} | {verdict} | {it.get('status')} | {sources} |"
        )
    lines.append("")
    lines.append("## 硬规则提示")
    for r in HARD_RULES_CATALOG:
        lines.append(f"- {r['text']}")
    return "\n".join(lines)


def corporate_action_hints(db: Session, codes: Sequence[str], asof: date) -> List[Dict[str, Any]]:
    """权益日提示：近 5 个自然日复权因子有变动则提示（能拿到多少提示多少）。"""
    out: List[Dict[str, Any]] = []
    start = (asof - timedelta(days=5)).isoformat()
    end = asof.isoformat()
    for code in codes:
        try:
            rows = db.execute(
                text(
                    """
                    SELECT CAST(trade_date AS TEXT), adj_factor
                    FROM stock_adj_factor
                    WHERE code = :c
                      AND trade_date >= :d0 AND trade_date <= :d1
                    ORDER BY trade_date DESC
                    LIMIT 5
                    """
                ),
                {"c": code, "d0": start, "d1": end},
            ).fetchall()
        except Exception:
            continue
        if len(rows) >= 2:
            try:
                a = float(rows[0][1])
                b = float(rows[1][1])
                if a and b and abs(a - b) / max(abs(b), 1e-9) > 1e-6:
                    out.append(
                        {
                            "code": code,
                            "hint": f"近几日复权因子有变动（{rows[1][0]}→{rows[0][0]}），请留意除权除息对成本与价区的影响；系统不自动调账。",
                        }
                    )
            except (TypeError, ValueError):
                continue
    return out


def run_alerts(db: Session, user_id: int, trade_date: date) -> Dict[str, Any]:
    """生成提醒载荷；调用方可再推送。不做自动下单。"""
    alerts: List[Dict[str, str]] = []
    data = get_checklist(db, user_id, trade_date)
    if data:
        for it in data.get("items") or []:
            if it.get("status") in ("confirmed", "ordered") and not it.get("fill"):
                alerts.append(
                    {
                        "type": "checklist_unfilled",
                        "level": "warning",
                        "text": f"{it.get('code')} 已确认/已下单但未回填成交",
                    }
                )
            pre = it.get("precheck") or {}
            if not pre.get("ok") and it.get("status") == "confirmed":
                alerts.append(
                    {
                        "type": "risk_threshold",
                        "level": "warning",
                        "text": f"{it.get('code')} 预检未通过仍已确认："
                        + "；".join(pre.get("reasons") or [])[:120],
                    }
                )
            # 价区触及：用最新价粗判
        codes = [it["code"] for it in data.get("items") or [] if it.get("zone_low") is not None]
        closes = _last_closes(db, codes)
        for it in data.get("items") or []:
            px = closes.get(it["code"])
            if px is None or it.get("zone_low") is None or it.get("zone_high") is None:
                continue
            lo, hi = float(it["zone_low"]), float(it["zone_high"])
            if lo <= px <= hi:
                alerts.append(
                    {
                        "type": "zone_touch",
                        "level": "info",
                        "text": f"{it.get('code')} 现价 {px} 落在观察价区 [{lo}-{hi}]",
                    }
                )
    hints = corporate_action_hints(
        db, [a.get("code") for a in (data or {}).get("items") or [] if a.get("code")], trade_date
    )
    for h in hints:
        alerts.append({"type": "corp_action", "level": "info", "text": f"{h['code']} {h['hint']}"})

    write_audit(
        db,
        user_id=user_id,
        action="alerts_run",
        entity_type="alerts",
        trade_date=trade_date,
        detail={"count": len(alerts)},
    )
    db.commit()
    return {"trade_date": trade_date.isoformat(), "alerts": alerts, "count": len(alerts)}


def list_audit(
    db: Session, user_id: int, *, limit: int = 50
) -> List[Dict[str, Any]]:
    rows = (
        db.query(TradeDeskAuditLog)
        .filter(TradeDeskAuditLog.user_id == user_id)
        .order_by(desc(TradeDeskAuditLog.created_at))
        .limit(max(1, min(200, limit)))
        .all()
    )
    return [
        {
            "id": r.id,
            "action": r.action,
            "entity_type": r.entity_type,
            "entity_id": r.entity_id,
            "trade_date": r.trade_date.isoformat() if r.trade_date else None,
            "detail": r.detail_json,
            "created_at": r.created_at.isoformat() if r.created_at else None,
        }
        for r in rows
    ]


def workbench(db: Session, user_id: int, trade_date: date) -> Dict[str, Any]:
    port = portfolio_snapshot(db, user_id)
    cl = get_checklist(db, user_id, trade_date)
    return {
        "trade_date": trade_date.isoformat(),
        "portfolio": port,
        "checklist": cl,
        "hard_rules_catalog": HARD_RULES_CATALOG,
        "no_auto_order": True,
    }
