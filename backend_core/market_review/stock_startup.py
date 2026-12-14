# -*- coding: utf-8 -*-
"""每日复盘：个股启动观察。

与板块启动观察同页。问的是谁从低迷开始动了，不给买卖价位。
启动须有 SMC 结构确认；仅 GMS 右侧不够。涨停/连板不进启动。
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from sqlalchemy import bindparam, text
from sqlalchemy.orm import Session

from backend_core.recommend.context_layers import normalize_stock_code
from backend_core.recommend.structure_rules import (
    BLOCKED_FLOW_KEYS,
    BULL_EVENT_KEYS,
    VOL_BREAKOUT_MIN,
    zone_from_levels,
)

logger = logging.getLogger(__name__)

STANCE_START = "启动"
STANCE_WATCH = "观察"
STANCE_HOLLOW = "不确认"

CAP_START = 15
CAP_WATCH = 15
CAP_HOLLOW = 10
_ROLE_BOARD_CAP = 30
_STANCE_RANK = {STANCE_START: 0, STANCE_WATCH: 1, STANCE_HOLLOW: 2}
_BOARD_WATCH_SIGNALS = frozenset({"improve_bid", "left_ambush"})
_RS_WEAK = 50.0


def _rollback(db: Session) -> None:
    try:
        db.rollback()
    except Exception:
        pass


def _num(value: Any) -> Optional[float]:
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _volume_ratio(asof_volume: Any, prior_volumes: Any) -> Optional[float]:
    current = _num(asof_volume)
    if current is None or current <= 0:
        return None
    sample: List[float] = []
    for value in list(prior_volumes or [])[-20:]:
        num = _num(value)
        if num is not None and num > 0:
            sample.append(num)
    if len(sample) < 10:
        return None
    return round(current / (sum(sample) / len(sample)), 4)


def board_dormant(
    *,
    board_startup_stance: Optional[str],
    signal_key: Optional[str],
    rotation_quadrant: Optional[str],
) -> bool:
    """主行业侧低迷代理：板在启动观察，或改善/左侧潜伏，或仍在落后象限。"""
    if board_startup_stance in (STANCE_START, STANCE_WATCH):
        return True
    if str(signal_key or "") in _BOARD_WATCH_SIGNALS:
        return True
    return str(rotation_quadrant or "") == "lagging"


def stock_dormant(
    *,
    board_is_dormant: bool,
    rs_rating: Optional[float],
    has_recent_bull: bool,
) -> bool:
    if board_is_dormant:
        return True
    if rs_rating is not None and rs_rating < _RS_WEAK:
        return True
    if not has_recent_bull:
        return True
    return False


def structure_confirmed(
    *,
    same_day_choch: bool,
    close: Any,
    level: Any,
    recent_bull: Optional[Dict[str, Any]],
) -> Tuple[bool, Optional[str], Optional[Dict[str, Any]]]:
    """返回 (是否确认, 结构标签, 价位带)。"""
    if same_day_choch:
        try:
            held = close is not None and level is not None and float(close) >= float(level)
        except (TypeError, ValueError):
            held = False
        if held:
            zone = None
            if recent_bull:
                zone = zone_from_levels(
                    close,
                    recent_bull.get("ob_dir"),
                    recent_bull.get("ob_low"),
                    recent_bull.get("ob_high"),
                    recent_bull.get("fvg_dir"),
                    recent_bull.get("fvg_low"),
                    recent_bull.get("fvg_high"),
                )
            return True, "结构转折", zone
    if recent_bull and str(recent_bull.get("event_key") or "") in BULL_EVENT_KEYS:
        zone = zone_from_levels(
            close,
            recent_bull.get("ob_dir"),
            recent_bull.get("ob_low"),
            recent_bull.get("ob_high"),
            recent_bull.get("fvg_dir"),
            recent_bull.get("fvg_low"),
            recent_bull.get("fvg_high"),
        )
        if zone is not None:
            key = str(recent_bull.get("event_key") or "")
            label = "看涨CHOCH" if key == "choch_bullish" else "看涨BOS"
            return True, label, zone
    return False, None, None


def classify_stock_startup(
    *,
    dormant: bool,
    board_signal_key: Optional[str],
    structure_ok: bool,
    structure_label: Optional[str],
    in_zone: bool,
    volume_ratio: Optional[float],
    stock_flow: Optional[float],
    gms_side: Optional[str],
    is_limit_up: bool,
    board_count: int,
    rs_rating: Optional[float],
) -> Optional[Dict[str, str]]:
    """返回 stance / reason / note。不够格返回 None。"""
    blocked = str(board_signal_key or "") in BLOCKED_FLOW_KEYS
    if blocked:
        return None
    if not dormant and not structure_ok and gms_side is None:
        return None

    limit_hot = bool(is_limit_up or board_count >= 2)
    vol_ok = volume_ratio is not None and volume_ratio >= VOL_BREAKOUT_MIN
    flow_out = stock_flow is not None and stock_flow < 0
    board_watch = str(board_signal_key or "") == "left_ambush"
    board_start = str(board_signal_key or "") == "improve_bid"

    # 不确认：位置像在修，资金或量能没跟
    if dormant and structure_ok and (flow_out or (volume_ratio is not None and volume_ratio < VOL_BREAKOUT_MIN)):
        note = "个股资金流出" if flow_out else "量比偏弱"
        return {
            "stance": STANCE_HOLLOW,
            "reason": structure_label or "结构",
            "note": f"位置在修、{note}",
        }
    if dormant and board_start and not structure_ok and flow_out:
        return {
            "stance": STANCE_HOLLOW,
            "reason": "板改善承接",
            "note": "板在修、个股资金没跟",
        }

    # 启动：严格结构 + 量比 + 非涨停连板
    if (
        dormant
        and structure_ok
        and (in_zone or structure_label == "结构转折")
        and vol_ok
        and not limit_hot
    ):
        return {
            "stance": STANCE_START,
            "reason": structure_label or "结构确认",
            "note": f"量比 {volume_ratio:.2f}" if volume_ratio is not None else "",
        }

    # 观察
    watch_bits: List[str] = []
    if limit_hot:
        watch_bits.append("涨停/连板，不追高")
    if board_watch:
        watch_bits.append("板左侧潜伏")
    if gms_side == "left":
        watch_bits.append("GMS左侧蓄势")
    if gms_side == "right" and dormant and not structure_ok:
        watch_bits.append("GMS右侧无结构")
    if structure_ok and not in_zone and structure_label != "结构转折":
        watch_bits.append("结构有、不在价位")
    if structure_ok and not vol_ok:
        watch_bits.append("结构有、量比未达标")
    if rs_rating is None and structure_ok:
        watch_bits.append("RS缺失")
    if dormant and board_start and not structure_ok:
        watch_bits.append("板已改善、个股等结构")

    if watch_bits and dormant:
        return {
            "stance": STANCE_WATCH,
            "reason": structure_label or watch_bits[0],
            "note": "；".join(watch_bits[:3]),
        }
    if watch_bits and (structure_ok or gms_side):
        # 非低迷但有信号：一般不进；涨停特例已要求 dormant 才观察
        return None
    return None


def _cap(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    caps = {STANCE_START: CAP_START, STANCE_WATCH: CAP_WATCH, STANCE_HOLLOW: CAP_HOLLOW}
    kept: Dict[str, List[Dict[str, Any]]] = {k: [] for k in caps}
    ordered = sorted(
        rows,
        key=lambda row: (
            _STANCE_RANK.get(str(row.get("stance")), 9),
            0 if row.get("structure_label") else 1,
            -(float(row.get("volume_ratio") or 0)),
            -(float(row.get("net_inflow") or 0)),
        ),
    )
    for row in ordered:
        stance = str(row.get("stance") or "")
        bucket = kept.get(stance)
        if bucket is None or len(bucket) >= caps[stance]:
            continue
        bucket.append(row)
    return kept[STANCE_START] + kept[STANCE_WATCH] + kept[STANCE_HOLLOW]


def _counts(rows: Sequence[Dict[str, Any]]) -> Dict[str, int]:
    return {
        "startup": sum(1 for row in rows if row.get("stance") == STANCE_START),
        "watch": sum(1 for row in rows if row.get("stance") == STANCE_WATCH),
        "hollow": sum(1 for row in rows if row.get("stance") == STANCE_HOLLOW),
    }


def _board_startup_map(board_startup: Optional[Dict[str, Any]]) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for row in (board_startup or {}).get("rows") or []:
        if str(row.get("board_kind") or row.get("board_type") or "") != "industry":
            continue
        code = str(row.get("board_code") or "").strip()
        stance = str(row.get("stance") or "").strip()
        if code and stance:
            out[code] = stance
    return out


def _load_flow(db: Session, asof: str) -> Dict[str, Any]:
    try:
        from backend_core.recommend.context_layers import _load_industry_flow_rotation

        return _load_industry_flow_rotation(db, asof)
    except Exception:
        logger.exception("个股启动：行业资金轮动加载失败")
        _rollback(db)
        return {"by_board": {}, "breadth": {}}


def _load_roles(db: Session, boards: Sequence[str], by_board: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {}
    try:
        from backend_core.board_roles.service import fetch_board_roles_payload
    except Exception:
        logger.exception("个股启动：角色模块不可用")
        return out
    for board_code in list(boards)[:_ROLE_BOARD_CAP]:
        flow = by_board.get(board_code) or {}
        try:
            payload = fetch_board_roles_payload(
                db,
                board_type="industry",
                board_code=board_code,
                board_code_source="tonghuashun",
                board_name=flow.get("board_name"),
            )
        except Exception:
            logger.exception("个股启动：板块角色失败 %s", board_code)
            _rollback(db)
            continue
        for stock in (payload or {}).get("stocks") or []:
            role = str(stock.get("board_role") or "")
            if role not in ("leader", "mid"):
                continue
            code = normalize_stock_code(stock.get("code"))
            if not code or code in out:
                continue
            out[code] = {
                "role": role,
                "role_label": stock.get("board_role_label") or ("龙头" if role == "leader" else "中军"),
                "name": stock.get("name"),
                "board_code": board_code,
                "board_name": flow.get("board_name") or stock.get("board_name"),
            }
    return out


def _recent_dates(db: Session, asof: str, n: int) -> List[str]:
    try:
        rows = db.execute(
            text(
                """
                SELECT DISTINCT CAST(date AS TEXT)
                FROM historical_quotes
                WHERE CAST(date AS TEXT) <= :asof
                ORDER BY 1 DESC
                LIMIT :n
                """
            ),
            {"asof": asof, "n": int(n)},
        ).fetchall()
    except Exception:
        logger.exception("个股启动：交易日加载失败")
        _rollback(db)
        return [asof]
    dates = [str(row[0])[:10] for row in rows if row[0]]
    return dates or [asof]


def _event_row(row: Any) -> Dict[str, Any]:
    return {
        "trade_date": str(row[1])[:10] if row[1] else "",
        "event_key": row[2],
        "level": row[3],
        "close": row[4],
        "ob_dir": row[5],
        "ob_low": row[6],
        "ob_high": row[7],
        "fvg_dir": row[8],
        "fvg_low": row[9],
        "fvg_high": row[10],
    }


def _events_between(db: Session, dates: Sequence[str], keys: Sequence[str]) -> Dict[str, Dict[str, Any]]:
    if not dates:
        return {}
    try:
        rows = db.execute(
            text(
                """
                SELECT code, trade_date::text, event_key, level, close,
                       nearest_ob_direction, nearest_ob_low, nearest_ob_high,
                       nearest_fvg_direction, nearest_fvg_low, nearest_fvg_high
                FROM smc_structure_events
                WHERE market_type = 'CN'
                  AND period = 'daily'
                  AND trade_date IN :dates
                  AND event_key IN :keys
                """
            ).bindparams(
                bindparam("dates", expanding=True),
                bindparam("keys", expanding=True),
            ),
            {"dates": list(dates), "keys": list(keys)},
        ).fetchall()
    except Exception:
        logger.exception("个股启动：SMC 加载失败")
        _rollback(db)
        return {}
    out: Dict[str, Dict[str, Any]] = {}
    for row in rows:
        code = normalize_stock_code(row[0])
        event = _event_row(row)
        prev = out.get(code)
        if prev is None or event["trade_date"] >= prev["trade_date"]:
            out[code] = event
    return out


def _load_rs(db: Session, asof: str, codes: Sequence[str]) -> Dict[str, float]:
    if not codes:
        return {}
    try:
        rows = db.execute(
            text(
                """
                SELECT DISTINCT ON (code) code, rs_rating
                FROM rs_ratings
                WHERE market_type = 'CN'
                  AND date <= :asof
                  AND code IN :codes
                  AND rs_rating IS NOT NULL
                ORDER BY code, date DESC
                """
            ).bindparams(bindparam("codes", expanding=True)),
            {"asof": asof, "codes": list(codes)},
        ).fetchall()
    except Exception:
        logger.exception("个股启动：RS 加载失败")
        _rollback(db)
        return {}
    out: Dict[str, float] = {}
    for code, rating in rows:
        num = _num(rating)
        if num is None:
            continue
        out[normalize_stock_code(code)] = num
    return out


def _load_price_volume(db: Session, codes: Sequence[str], asof: str) -> Dict[str, Dict[str, Any]]:
    if not codes:
        return {}
    try:
        rows = db.execute(
            text(
                """
                SELECT code, date::text, open, high, close, volume
                FROM (
                    SELECT code, date, open, high, close, volume,
                           ROW_NUMBER() OVER (
                               PARTITION BY code ORDER BY CAST(date AS TEXT) DESC
                           ) AS rn
                    FROM historical_quotes
                    WHERE code IN :codes
                      AND CAST(date AS TEXT) <= :asof
                ) q
                WHERE rn <= 21
                """
            ).bindparams(bindparam("codes", expanding=True)),
            {"codes": list(set(codes)), "asof": asof},
        ).fetchall()
    except Exception:
        logger.exception("个股启动：行情加载失败")
        _rollback(db)
        return {}
    grouped: Dict[str, List[Dict[str, Any]]] = {}
    for row in rows:
        code = normalize_stock_code(row[0])
        if not code:
            continue
        grouped.setdefault(code, []).append(
            {
                "date": str(row[1])[:10] if row[1] else "",
                "open": _num(row[2]),
                "high": _num(row[3]),
                "close": _num(row[4]),
                "volume": _num(row[5]),
            }
        )
    out: Dict[str, Dict[str, Any]] = {}
    for code, bars in grouped.items():
        bars.sort(key=lambda item: item["date"])
        prior = [item for item in bars if item["date"] < asof][-20:]
        today = next((item for item in bars if item["date"] == asof), None)
        out[code] = {
            "open": None if today is None else today.get("open"),
            "close": None if today is None else today.get("close"),
            "volume": None if today is None else today.get("volume"),
            "prior_volumes": [item.get("volume") for item in prior],
        }
    return out


def _load_stock_flow(db: Session, asof: str, codes: Sequence[str]) -> Dict[str, float]:
    if not codes:
        return {}
    try:
        from backend_core.recommend.context_layers import _load_stock_flow as load_flow

        return load_flow(db, asof, codes)
    except Exception:
        logger.exception("个股启动：个股资金流加载失败")
        _rollback(db)
        return {}


def _load_zt_meta(db: Session, asof: str, codes: Sequence[str]) -> Dict[str, Dict[str, Any]]:
    if not codes:
        return {}
    try:
        rows = db.execute(
            text(
                """
                SELECT code, board_count, change_percent
                FROM stock_zt_pool_daily
                WHERE trade_date = :asof
                  AND code IN :codes
                """
            ).bindparams(bindparam("codes", expanding=True)),
            {"asof": asof[:10], "codes": list(codes)},
        ).fetchall()
    except Exception:
        logger.exception("个股启动：涨停池加载失败")
        _rollback(db)
        return {}
    out: Dict[str, Dict[str, Any]] = {}
    for code, board_count, chg in rows:
        norm = normalize_stock_code(code)
        try:
            bc = int(board_count or 0)
        except (TypeError, ValueError):
            bc = 0
        out[norm] = {"board_count": bc, "change_percent": _num(chg)}
    return out


def _load_gms(db: Session, asof: str, codes: Sequence[str]) -> Dict[str, str]:
    """code -> left|right。读默认配置下当日有买点的 trace。"""
    if not codes:
        return {}
    try:
        from backend_api.models import GMSSignalTrace, GMSStrategyConfig
        from backend_core.recommend.candidates import _default_config_id
        from sqlalchemy import or_

        cid = _default_config_id(db, GMSStrategyConfig)
        if cid is None:
            return {}
        rows = (
            db.query(GMSSignalTrace)
            .filter(
                GMSSignalTrace.date == asof,
                GMSSignalTrace.config_id == int(cid),
                GMSSignalTrace.market_type == "CN",
                GMSSignalTrace.code.in_(list(codes)),
                or_(
                    GMSSignalTrace.left_buy_signal.is_(True),
                    GMSSignalTrace.right_buy_signal.is_(True),
                ),
            )
            .all()
        )
    except Exception:
        logger.exception("个股启动：GMS trace 加载失败")
        _rollback(db)
        return {}
    out: Dict[str, str] = {}
    for row in rows:
        code = normalize_stock_code(row.code)
        if not code:
            continue
        if getattr(row, "left_buy_signal", False):
            out[code] = "left"
        elif getattr(row, "right_buy_signal", False):
            out[code] = "right"
    return out


def _quotes_limit_flags(db: Session, codes: Sequence[str], asof: str) -> Dict[str, Dict[str, Any]]:
    try:
        from backend_core.recommend.env import load_quotes_snapshot

        return load_quotes_snapshot(db, codes, asof)
    except Exception:
        logger.exception("个股启动：涨跌幅快照失败")
        _rollback(db)
        return {}


def build_stock_startup_watch(
    db: Session,
    trade_date: str,
    *,
    board_startup: Optional[Dict[str, Any]] = None,
    env_weak: bool = False,
) -> Dict[str, Any]:
    """生成个股启动观察。候选池收窄，不全市场现算。"""
    day = str(trade_date or "")[:10]
    empty = {
        "rows": [],
        "summary": "个股启动观察未覆盖。",
        "counts": {"startup": 0, "watch": 0, "hollow": 0},
        "covered": False,
        "disclaimer": "规则合成参考，非投资建议。启动观察不给买卖点；价位见结构资金。",
    }
    flow = _load_flow(db, day)
    by_board = flow.get("by_board") or {}
    board_stance = _board_startup_map(board_startup)

    focus_boards: List[str] = []
    for code, item in by_board.items():
        key = str(item.get("signal_key") or "")
        if code in board_stance or key in _BOARD_WATCH_SIGNALS:
            focus_boards.append(str(code))
    focus_boards = list(dict.fromkeys(focus_boards))[:_ROLE_BOARD_CAP]

    roles = _load_roles(db, focus_boards, by_board)
    dates = _recent_dates(db, day, 5)
    recent_bull = _events_between(db, dates, list(BULL_EVENT_KEYS))
    same_day_choch = _events_between(db, [day], ("choch_bullish",))

    codes: Set[str] = set(roles.keys()) | set(recent_bull.keys()) | set(same_day_choch.keys())
    if not codes:
        empty["summary"] = "当日无候选个股（板启动池与结构事件皆空）。"
        if env_weak:
            empty["summary"] += "环境偏弱，仅观察、不当作可买清单。"
        return empty

    from backend_core.recommend.env import load_stock_names, map_stocks_to_ths_industry

    industry_of = map_stocks_to_ths_industry(db, list(codes))
    # 补上映射到关注板的股票（仅有事件、角色未覆盖时）
    for code, meta in industry_of.items():
        board_code = str(meta.get("board_code") or "")
        if board_code and board_code in set(focus_boards) | set(board_stance):
            codes.add(code)

    code_list = sorted(codes)
    names = load_stock_names(db, code_list)
    rs_map = _load_rs(db, day, code_list)
    pv = _load_price_volume(db, code_list, day)
    stock_flow = _load_stock_flow(db, day, code_list)
    zt_meta = _load_zt_meta(db, day, code_list)
    quotes = _quotes_limit_flags(db, code_list, day)
    gms = _load_gms(db, day, code_list)
    from backend_core.recommend.smc_sweep_align import load_recent_bull_sweeps, note_with_sweep

    sweeps = load_recent_bull_sweeps(db, code_list, day)

    rows: List[Dict[str, Any]] = []
    for code in code_list:
        ind = industry_of.get(code) or {}
        board_code = str(ind.get("board_code") or (roles.get(code) or {}).get("board_code") or "")
        board_name = str(
            ind.get("board_name")
            or (roles.get(code) or {}).get("board_name")
            or board_code
            or ""
        )
        board_item = by_board.get(board_code) or {}
        signal_key = str(board_item.get("signal_key") or "") or None
        board_is_dormant = board_dormant(
            board_startup_stance=board_stance.get(board_code),
            signal_key=signal_key,
            rotation_quadrant=board_item.get("rotation_quadrant"),
        )
        recent = recent_bull.get(code)
        choch = same_day_choch.get(code)
        has_recent = recent is not None
        rs = rs_map.get(code)
        dormant = stock_dormant(
            board_is_dormant=board_is_dormant,
            rs_rating=rs,
            has_recent_bull=has_recent,
        )
        bar = pv.get(code) or {}
        close = bar.get("close")
        if close is None:
            close = (quotes.get(code) or {}).get("close")
        structure_ok, structure_label, zone = structure_confirmed(
            same_day_choch=choch is not None,
            close=close if choch is None else (choch.get("close") or close),
            level=None if choch is None else choch.get("level"),
            recent_bull=choch or recent,
        )
        # 当日 CHOCH 用事件 close 比价；区间事件用行情 close
        compare_close = close
        if choch is not None and choch.get("close") is not None:
            compare_close = choch.get("close")
        in_zone = False
        if zone is not None:
            in_zone = True
        elif recent is not None:
            zone2 = zone_from_levels(
                compare_close,
                recent.get("ob_dir"),
                recent.get("ob_low"),
                recent.get("ob_high"),
                recent.get("fvg_dir"),
                recent.get("fvg_low"),
                recent.get("fvg_high"),
            )
            in_zone = zone2 is not None
            zone = zone or zone2

        vol_ratio = _volume_ratio(bar.get("volume"), bar.get("prior_volumes"))
        flow_net = stock_flow.get(code)
        zt = zt_meta.get(code) or {}
        q = quotes.get(code) or {}
        board_count = int(zt.get("board_count") or 0)
        is_limit = bool(q.get("is_limit_up") or board_count >= 1)

        verdict = classify_stock_startup(
            dormant=dormant,
            board_signal_key=signal_key,
            structure_ok=structure_ok,
            structure_label=structure_label,
            in_zone=in_zone,
            volume_ratio=vol_ratio,
            stock_flow=flow_net,
            gms_side=gms.get(code),
            is_limit_up=is_limit,
            board_count=board_count,
            rs_rating=rs,
        )
        if not verdict:
            continue
        role = roles.get(code) or {}
        yi = None if flow_net is None else round(flow_net / 1e8, 2)
        pct = q.get("pct_chg")
        if pct is None:
            pct = zt.get("change_percent")
        note = verdict["note"]
        # 仅结构已确认时附加扫单证据；无扫单不否决
        if structure_ok:
            note = note_with_sweep(note, sweeps.get(code))
        rows.append(
            {
                "code": code,
                "name": names.get(code) or role.get("name") or code,
                "stance": verdict["stance"],
                "reason": verdict["reason"],
                "note": note,
                "board_code": board_code or None,
                "board_name": board_name or None,
                "board_signal": board_item.get("signal_label") or signal_key,
                "structure_label": structure_label,
                "gms_side": gms.get(code),
                "role": role.get("role"),
                "role_label": role.get("role_label"),
                "rs_rating": rs,
                "volume_ratio": vol_ratio,
                "net_inflow": flow_net,
                "net_inflow_yi": yi,
                "change_percent": pct,
                "is_limit_up": is_limit,
                "board_count": board_count if board_count else None,
                "has_recent_bull_sweep": code in sweeps,
            }
        )

    selected = _cap(rows)
    counts = _counts(selected)
    summary = (
        f"个股启动观察：启动 {counts['startup']}、观察 {counts['watch']}、不确认 {counts['hollow']}。"
        "启动须 SMC 结构确认；涨停/连板不进启动。不做买卖点，价位见结构资金。"
    )
    if env_weak:
        summary += "环境偏弱，仅观察、不当作可买清单。"
    return {
        "rows": selected,
        "summary": summary,
        "counts": counts,
        "covered": True,
        "disclaimer": "规则合成参考，非投资建议。启动观察不给买卖点；价位见结构资金。",
    }
