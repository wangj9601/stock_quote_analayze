# -*- coding: utf-8 -*-
"""板块多策略信号聚合：行业/概念板 × GMS/URT/SBBR/RPE + 买卖建议。"""

from __future__ import annotations

import logging
import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from typing import Any, Dict, List, Optional, Sequence, Tuple

from sqlalchemy import bindparam, text
from sqlalchemy.orm import Session

from backend_core.analysis.classic_levels import (
    OHLC_LOOKBACK,
    attach_reference_levels_batch,
)
from backend_core.analysis.trade_advice import build_trade_advice

logger = logging.getLogger(__name__)

STRATEGY_KEYS = ("gms", "urt", "sbbr", "rpe")

# 板块分析「GMS 命中」最低总分（默认 70；买点亦须达标，保证表格/计数/PDF 一致）
BOARD_GMS_HIT_MIN_SCORE = 70.0
BOARD_SIGNALS_MAX_BOARDS = 200
BOARD_SIGNALS_MAX_MEMBERS = 3000


class BoardSignalsLimitError(ValueError):
    """板块分析超板数/超成分上限错误（路由层返回 400）。"""


def _norm_code(c: Any) -> str:
    return str(c or "").strip()


def _f_num(v: Any) -> Optional[float]:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    if x != x:
        return None
    return x


def _extract_range_box_from_hits(hits: Sequence[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """从形态命中提取箱体上下沿：独立 range_box 优先，其次双顶双底交织。"""
    active = [
        h
        for h in (hits or [])
        if isinstance(h, dict) and str(h.get("status") or "") not in ("invalidated",)
    ]
    for h in active:
        if str(h.get("pattern_type") or "") != "range_box":
            continue
        lv = h.get("key_levels") if isinstance(h.get("key_levels"), dict) else {}
        lo = _f_num(lv.get("box_low") if lv.get("box_low") is not None else lv.get("lower"))
        hi = _f_num(lv.get("box_high") if lv.get("box_high") is not None else lv.get("upper"))
        if lo is None:
            lo = _f_num(h.get("box_low"))
        if hi is None:
            hi = _f_num(h.get("box_high"))
        if lo is not None and hi is not None and hi > lo:
            return {
                "box_low": round(lo, 2),
                "box_high": round(hi, 2),
                "source": "range_box",
                "status": str(h.get("status") or ""),
                "confidence": h.get("confidence"),
                "label": "箱体震荡",
            }
    for h in active:
        lv = h.get("key_levels") if isinstance(h.get("key_levels"), dict) else {}
        if not (h.get("range_box") or h.get("bias_mix") or lv.get("range_box") or lv.get("bias_mix")):
            continue
        lo = _f_num(lv.get("box_low") if lv.get("box_low") is not None else h.get("box_low"))
        hi = _f_num(lv.get("box_high") if lv.get("box_high") is not None else h.get("box_high"))
        if lo is not None and hi is not None and hi > lo:
            return {
                "box_low": round(lo, 2),
                "box_high": round(hi, 2),
                "source": "double_mix",
                "status": str(h.get("status") or ""),
                "confidence": h.get("confidence"),
                "label": "箱体震荡",
            }
    return None


def _board_index_range_box(
    db: Session,
    *,
    board_kind: str,
    board_code: str,
) -> Optional[Dict[str, Any]]:
    """单板指数日 K 上跑形态，提取箱体震荡压力/支撑。"""
    code = _norm_code(board_code)
    if not code:
        return None
    kind = "concept" if (board_kind or "").strip().lower() == "concept" else "industry"
    try:
        if kind == "concept":
            from backend_core.analysis.concept_index_bars import (
                concept_bar_lookback,
                load_concept_board_ohlc_asc,
            )

            bars = load_concept_board_ohlc_asc(
                db, code, lookback=max(160, int(concept_bar_lookback()))
            )
        else:
            from backend_core.analysis.industry_index_bars import (
                industry_bar_lookback,
                load_industry_board_ohlc_asc,
            )

            bars = load_industry_board_ohlc_asc(
                db, code, lookback=max(160, int(industry_bar_lookback()))
            )
        if not bars or len(bars) < 40:
            return None
        from backend_core.analysis.chart_patterns.engine import detect_all

        hits = detect_all(
            bars,
            types=["range_box", "double_extremes"],
            include_invalidated=False,
        )
        return _extract_range_box_from_hits(hits)
    except Exception as e:
        logger.warning("board index range_box failed %s/%s: %s", kind, code, e)
        try:
            db.rollback()
        except Exception:
            pass
        return None


def _gms_score_total(row: Optional[Dict[str, Any]]) -> Optional[float]:
    """读取 GMS 总分：优先 score_total，其次 total_score。"""
    if not row:
        return None
    for k in ("score_total", "total_score"):
        v = row.get(k)
        if v is None or v == "":
            continue
        try:
            return float(v)
        except (TypeError, ValueError):
            continue
    return None


def _gms_is_left_or_right_buy(row: Optional[Dict[str, Any]]) -> bool:
    """是否已明确判定为左侧或右侧买点。"""
    if not row:
        return False
    if row.get("left_buy_signal") or row.get("right_buy_signal"):
        return True
    return str(row.get("buy_type") or "") in ("左侧", "右侧")


def load_board_member_codes(
    db: Session,
    *,
    board_kind: str,
    board_code: str,
) -> Tuple[List[str], Dict[str, str]]:
    """返回 (codes, {code: name})。"""
    from backend_core.strategies.rpe.data_loader import RPEDataLoader

    kind = "concept" if (board_kind or "").strip().lower() == "concept" else "industry"
    members = RPEDataLoader(db).load_board_members(board_code, board_kind=kind) or []
    codes: List[str] = []
    names: Dict[str, str] = {}
    for m in members:
        code = _norm_code(m.get("code") or m.get("stock_code"))
        if not code:
            continue
        codes.append(code)
        names[code] = str(m.get("name") or m.get("stock_name") or "")
    return codes, names


def batch_load_ohlc_bars(
    db: Session,
    codes: Sequence[str],
    *,
    lookback: int = OHLC_LOOKBACK,
) -> Dict[str, List[Dict[str, Any]]]:
    """批量取 A 股日线近 lookback 根 high/low/close/volume（按 code 截断）。"""
    codes = [_norm_code(c) for c in codes if _norm_code(c)]
    if not codes:
        return {}
    # 多取余量再截断
    fetch_n = max(int(lookback) * 2, int(lookback) + 10)
    try:
        sql = text(
            """
            SELECT code, trade_date, high, low, close, volume
            FROM (
                SELECT code,
                       date AS trade_date,
                       high, low, close, volume,
                       ROW_NUMBER() OVER (PARTITION BY code ORDER BY date DESC) AS rn
                FROM historical_quotes
                WHERE code IN :codes
                  AND high IS NOT NULL AND low IS NOT NULL AND close IS NOT NULL
            ) t
            WHERE rn <= :lim
            ORDER BY code, trade_date
            """
        ).bindparams(bindparam("codes", expanding=True))
        rows = db.execute(sql, {"codes": codes, "lim": fetch_n}).fetchall()
    except Exception as e:
        logger.warning("batch_load_ohlc_bars failed: %s", e)
        try:
            db.rollback()
        except Exception:
            pass
        return {}

    by: Dict[str, List[Dict[str, Any]]] = {}
    for r in rows:
        code = _norm_code(r[0])
        d = r[1]
        if hasattr(d, "strftime"):
            ds = d.strftime("%Y-%m-%d")
        else:
            ds = str(d)[:10]
        by.setdefault(code, []).append(
            {
                "date": ds,
                "high": r[2],
                "low": r[3],
                "close": r[4],
                "volume": r[5] if len(r) > 5 else None,
            }
        )
    # 已按 date ASC；保留末 lookback
    out: Dict[str, List[Dict[str, Any]]] = {}
    for code, bars in by.items():
        out[code] = bars[-int(lookback) :] if len(bars) > lookback else bars
    return out


def _filter_gms(
    items: List[Dict[str, Any]],
    *,
    min_score: float = 0.0,
    require_min_score: bool = False,
) -> List[Dict[str, Any]]:
    """GMS 命中过滤。

    - require_min_score=False（默认，兼容选股/个股多策略）：左/右买点，或总分 ≥ min_score
      （min_score=0 时仅买点）。
    - require_min_score=True（板块分析）：总分 ≥ min_score **且** 明确左侧或右侧买点。
    """
    thr = float(min_score or 0.0)
    out = []
    for r in items or []:
        if require_min_score:
            if not _gms_is_left_or_right_buy(r):
                continue
            sc = _gms_score_total(r)
            if sc is not None and sc >= thr:
                out.append(r)
            continue
        if _gms_is_left_or_right_buy(r):
            out.append(r)
            continue
        if thr > 0:
            sc = _gms_score_total(r)
            if sc is not None and sc >= thr:
                out.append(r)
    return out


def _filter_urt(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [r for r in (items or []) if r.get("buy_signal")]


def _filter_sbbr(
    items: List[Dict[str, Any]],
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    entry, watch = [], []
    for r in items or []:
        if r.get("entry_signal"):
            entry.append(r)
        elif r.get("bottom_matched"):
            watch.append(r)
    return entry, watch


def _filter_rpe(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out = []
    for r in items or []:
        if r.get("entry_signal") or r.get("watch_only"):
            out.append(r)
            continue
        sig = str(r.get("signal_type") or "").lower()
        if sig in ("catch_up", "lead"):
            out.append(r)
    return out


def _run_gms(db: Session, codes: List[str]) -> List[Dict[str, Any]]:
    from backend_core.strategies.gms.board_resonance import (
        enrich_results_with_board_resonance,
    )
    from backend_core.strategies.gms.frontend_interface import GMSFrontendInterface

    iface = GMSFrontendInterface(db)
    rows = iface.get_selection_results(
        stock_pool=list(codes), market="cn", trace_only=False
    )
    if isinstance(rows, tuple):
        rows = rows[0]
    rows = list(rows or [])
    try:
        enrich_results_with_board_resonance(db, rows, config=iface.config)
    except Exception as e:
        logger.debug("gms board resonance enrich skip: %s", e)
    # 板块分析：GMS 命中固定要求总分 ≥ BOARD_GMS_HIT_MIN_SCORE 且明确左/右买点；接口/配置更高则取更大值
    min_sc = float(BOARD_GMS_HIT_MIN_SCORE)
    iface_sc = float(getattr(iface, "min_score", 0) or 0)
    if iface_sc > min_sc:
        min_sc = iface_sc
    cfg_sc = (iface.config or {}).get("min_score") if isinstance(iface.config, dict) else None
    if cfg_sc is not None:
        try:
            min_sc = max(min_sc, float(cfg_sc))
        except (TypeError, ValueError):
            pass
    return _filter_gms(rows, min_score=min_sc, require_min_score=True)


def _run_urt(db: Session, codes: List[str]) -> List[Dict[str, Any]]:
    from backend_core.strategies.urt.frontend_interface import URTFrontendInterface

    result = URTFrontendInterface.screen(
        db,
        scope="watchlist",
        stock_codes=list(codes),
        limit=max(len(codes), 50),
        prefer_cache=True,
        force_realtime=False,
    )
    rows = (result or {}).get("data") if isinstance(result, dict) else result
    return _filter_urt(list(rows or []))


def _run_sbbr(db: Session, codes: List[str]) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    from backend_core.strategies.sbbr.strategy_engine import SBBRStrategyEngine

    engine = SBBRStrategyEngine(db_session=db)
    rows = engine.screen(
        codes=list(codes),
        require_entry=False,
        require_size=False,
        require_bottom=False,
        max_results=max(len(codes), 100),
    )
    return _filter_sbbr(list(rows or []))


def _run_rpe(
    db: Session,
    *,
    board_code: Optional[str] = None,
    board_codes: Optional[Sequence[str]] = None,
    board_kind: str,
    target_codes: Optional[Sequence[str]] = None,
    min_max_results: Optional[int] = None,
) -> List[Dict[str, Any]]:
    from backend_core.strategies.rpe.frontend_interface import RPEFrontendInterface

    codes_list = [
        _norm_code(c)
        for c in (list(board_codes) if board_codes else ([board_code] if board_code else []))
        if c
    ]
    codes_list = [c for c in codes_list if c]
    if not codes_list:
        return []
    filter_codes = (
        [_norm_code(c) for c in target_codes if _norm_code(c)]
        if target_codes
        else None
    )
    # 传入角色股 codes 缩小逐股评估，同时不截断结果；全成分板块分析亦覆盖并集规模
    if filter_codes:
        max_res = max(5000, len(filter_codes) * 2)
    elif min_max_results is not None:
        max_res = max(5000, int(min_max_results))
    else:
        max_res = max(500, min(5000, len(codes_list) * 20))
    result = RPEFrontendInterface.get_selection_results(
        db=db,
        scope="industry_board" if board_kind == "industry" else "concept_board",
        board_codes=codes_list,
        codes=filter_codes,
        board_kind=board_kind,
        max_results=max_res,
    )
    rows = (result or {}).get("data") if isinstance(result, dict) else result
    return _filter_rpe(list(rows or []))


def _item_code(row: Dict[str, Any]) -> str:
    return _norm_code(row.get("code") or row.get("stock_code") or row.get("symbol"))


def _enrich_items(
    strategy: str,
    items: List[Dict[str, Any]],
    *,
    names: Dict[str, str],
    ref_by_code: Dict[str, Dict[str, Any]],
    role_by_code: Optional[Dict[str, Any]] = None,
    last_close_by_code: Optional[Dict[str, float]] = None,
) -> List[Dict[str, Any]]:
    closes = last_close_by_code or {}
    out = []
    for raw in items:
        row = dict(raw)
        code = _item_code(row)
        if code and not row.get("name"):
            row["name"] = names.get(code) or row.get("stock_name")
        if role_by_code and code in role_by_code:
            row["role_tags"] = role_by_code[code]
        ref = ref_by_code.get(code)
        lc = closes.get(code)
        if lc is None and isinstance(ref, dict) and ref.get("last_close") is not None:
            try:
                lc = float(ref["last_close"])
            except (TypeError, ValueError):
                lc = None
        if lc is None:
            for k in ("close", "latest_price", "price", "last_close"):
                if row.get(k) is not None:
                    try:
                        lc = float(row[k])
                        break
                    except (TypeError, ValueError):
                        pass
        if lc is not None:
            row["last_close"] = round(float(lc), 2)
        row["trade_advice"] = build_trade_advice(strategy, row, reference_levels=ref)
        adv = row["trade_advice"] if isinstance(row["trade_advice"], dict) else {}
        st = row.get("structure") if isinstance(row.get("structure"), dict) else {}
        p_dist = row.get("last_close")
        p_src = "daily_close" if p_dist is not None else None
        if p_dist is None:
            rt_p = _f_num(row.get("current_price") or row.get("latest_price") or row.get("price"))
            if rt_p is not None and rt_p > 0:
                p_dist = round(rt_p, 2)
                p_src = "realtime_price"
        kde_s = adv.get("kde_support") or row.get("nearest_support") or st.get("nearest_support")
        kde_r = adv.get("kde_resistance") or row.get("nearest_resistance") or st.get("nearest_resistance")
        box_s = row.get("box_support") or adv.get("box_support") or st.get("box_support")
        box_r = row.get("box_resistance") or adv.get("box_resistance") or st.get("box_resistance")
        lv_metrics = _compute_nearest_level_metrics(
            p_dist,
            kde_s,
            kde_r,
            ref,
            box_support=box_s,
            box_resistance=box_r,
        )
        row["price_for_distance"] = p_dist
        row["price_source"] = p_src
        row.update(lv_metrics)
        out.append(row)
    return out


def _role_tag_map_from_extracted(extracted: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """从 extract_leader_mid_from_payload 摘要构建角色标签映射（统一 board_leader/board_mid，单板龙头覆盖中军）。"""
    m: Dict[str, Any] = {}
    if not isinstance(extracted, dict):
        return m
    for x in extracted.get("leaders") or []:
        c = _norm_code(x.get("code") or x.get("stock_code"))
        if c:
            m[c] = [{"id": "board_leader", "label": "龙头"}]
    for x in extracted.get("mids") or []:
        c = _norm_code(x.get("code") or x.get("stock_code"))
        if c and c not in m:
            m[c] = [{"id": "board_mid", "label": "中军"}]
    return m


def _role_tag_map(db: Session, board_kind: str, board_code: str) -> Dict[str, Any]:
    try:
        from backend_core.board_roles.service import (
            extract_leader_mid_from_payload,
            fetch_board_roles_payload,
        )

        kind = "concept" if board_kind == "concept" else "industry"
        payload = fetch_board_roles_payload(
            db,
            board_type=kind,
            board_code=board_code,
            board_code_source="tonghuashun",
        )
        extracted = extract_leader_mid_from_payload(payload or {})
        return _role_tag_map_from_extracted(extracted)
    except Exception as e:
        logger.debug("role tags skip: %s", e)
        return {}


def _norm_role_tag_id(raw_id: Any) -> str:
    s = str(raw_id or "").strip().lower()
    if s in ("board_leader", "leader"):
        return "board_leader"
    if s in ("board_mid", "mid"):
        return "board_mid"
    return s


def _merge_role_tag_maps(*maps: Dict[str, Any]) -> Dict[str, Any]:
    """合并多板角色标签：兼容新旧 ID，同码保留龙头优先，避免中军 tag 盖过龙头。"""
    out: Dict[str, Any] = {}
    for m in maps:
        for code, tags in (m or {}).items():
            c = _norm_code(code)
            if not c:
                continue
            prev = list(out.get(c) or [])
            for t in tags or []:
                if not isinstance(t, dict):
                    continue
                tid = _norm_role_tag_id(t.get("id"))
                if tid == "board_leader":
                    prev = [
                        x
                        for x in prev
                        if _norm_role_tag_id(x.get("id")) not in ("board_mid", "board_leader")
                    ]
                    norm_t = dict(t)
                    norm_t["id"] = "board_leader"
                    norm_t.setdefault("label", "龙头")
                    prev.append(norm_t)
                elif tid == "board_mid":
                    if any(
                        _norm_role_tag_id(x.get("id")) in ("board_leader", "board_mid")
                        for x in prev
                    ):
                        continue
                    norm_t = dict(t)
                    norm_t["id"] = "board_mid"
                    norm_t.setdefault("label", "中军")
                    prev.append(norm_t)
                else:
                    key = (tid, str(t.get("label") or ""))
                    seen = {
                        (_norm_role_tag_id(x.get("id")), str(x.get("label") or ""))
                        for x in prev
                        if isinstance(x, dict)
                    }
                    if key not in seen:
                        prev.append(t)
            out[c] = prev
    return out


def _attach_board_membership(
    items: List[Dict[str, Any]],
    boards_by_code: Dict[str, List[Dict[str, str]]],
) -> List[Dict[str, Any]]:
    if not boards_by_code:
        return items
    for row in items:
        c = _item_code(row)
        boards = list(boards_by_code.get(c) or [])
        if boards:
            row["boards"] = boards
            row["board_labels"] = "、".join(
                str(b.get("board_name") or b.get("board_code") or "")
                for b in boards
                if b
            )
    return items


def _load_board_gates_by_code(
    db: Session,
    *,
    board_kind: str,
    board_code_source: str,
    board_codes: Sequence[str],
) -> Dict[str, Dict[str, Any]]:
    """按 (board_kind, board_code_source, 规范 board_codes) 精准查最新一日板块入场闸门。

    表不存在、空表或查询异常时安全降级返回 {}，不阻塞板块分析主流程。
    """
    uniq = list(dict.fromkeys(_norm_code(c) for c in (board_codes or []) if _norm_code(c)))
    if not uniq:
        return {}
    kind = "concept" if (board_kind or "").strip().lower() == "concept" else "industry"
    src = (board_code_source or "tonghuashun").strip() or "tonghuashun"
    try:
        sql = text(
            """
            SELECT board_code, trade_date, board_name, trade_observe_flag,
                   short_state, midlong_state, conflict_action, shadow_hard_filter_hint
            FROM (
                SELECT board_code, trade_date, board_name, trade_observe_flag,
                       short_state, midlong_state, conflict_action, shadow_hard_filter_hint,
                       ROW_NUMBER() OVER (PARTITION BY board_code ORDER BY trade_date DESC) AS rn
                FROM board_gate_daily
                WHERE board_kind = :kind
                  AND board_code_source = :src
                  AND board_code IN :codes
            ) t
            WHERE rn = 1
            """
        ).bindparams(bindparam("codes", expanding=True))
        rows = db.execute(sql, {"kind": kind, "src": src, "codes": uniq}).fetchall()
        out: Dict[str, Dict[str, Any]] = {}
        for r in rows:
            bc = _norm_code(r[0])
            if not bc:
                continue
            d = r[1]
            ds = d.strftime("%Y-%m-%d") if hasattr(d, "strftime") else str(d or "")[:10]
            out[bc] = {
                "board_code": bc,
                "board_kind": kind,
                "board_code_source": src,
                "trade_date": ds,
                "board_name": r[2],
                "trade_observe_flag": bool(r[3]),
                "short_state": r[4],
                "midlong_state": None if kind == "concept" else r[5],
                "conflict_action": r[6],
                "shadow_hard_filter_hint": r[7],
            }
        return out
    except Exception as e:
        logger.debug("load board_gate_daily batch skip: %s", e)
        try:
            db.rollback()
        except Exception:
            pass
        return {}


def _board_analysis_concurrency_config(override: Optional[bool] = None) -> Tuple[bool, int]:
    """板块全成分并发开关：默认关闭（0），待实测确认连接池余量后再开启。"""
    if override is not None:
        enabled = bool(override)
    else:
        raw = str(os.getenv("BOARD_ANALYSIS_CONCURRENCY_ENABLED", "0")).strip().lower()
        enabled = raw in ("1", "true", "yes", "on")
    try:
        workers = int(os.getenv("BOARD_ANALYSIS_MAX_WORKERS", "2"))
    except (TypeError, ValueError):
        workers = 2
    workers = max(1, min(3, workers))
    return enabled, workers


def collect_board_signals(
    db: Session,
    *,
    board_kind: str,
    board_code: str = "",
    board_codes: Optional[Sequence[str]] = None,
    board_code_source: str = "tonghuashun",
    strategies: Optional[Sequence[str]] = None,
    board_name: Optional[str] = None,
    max_boards: int = BOARD_SIGNALS_MAX_BOARDS,
    max_members: int = BOARD_SIGNALS_MAX_MEMBERS,
    include_gates: bool = True,
    concurrent: Optional[bool] = None,
) -> Dict[str, Any]:
    kind = "concept" if (board_kind or "").strip().lower() == "concept" else "industry"
    src = board_code_source or "tonghuashun"
    multi_codes = [
        _norm_code(c) for c in (board_codes or []) if c and str(c).strip()
    ]
    seen_bc: set = set()
    multi_codes = [c for c in multi_codes if c and not (c in seen_bc or seen_bc.add(c))]
    if not multi_codes and board_code:
        multi_codes = [_norm_code(board_code)]
        multi_codes = [c for c in multi_codes if c]
    if len(multi_codes) > max_boards:
        raise BoardSignalsLimitError(
            f"单次最多分析 {max_boards} 个板块，当前选中 {len(multi_codes)} 个，请缩小板块范围"
        )

    wanted = [
        s.strip().lower()
        for s in (strategies or STRATEGY_KEYS)
        if s and s.strip().lower() in STRATEGY_KEYS
    ]
    if not wanted:
        wanted = list(STRATEGY_KEYS)

    # 统一规范板码解析（成分批量、角色批量、RPE 共用同一规范板码）
    from backend_api.utils.industry_board_query import (
        list_boards_constituent_codes_batch,
        resolve_board_for_roles,
    )
    from backend_core.board_roles.service import fetch_boards_roles_batch

    resolved_boards: List[Dict[str, Any]] = []
    missing_codes: List[str] = []
    seen_canonical: set = set()
    for req_bc in multi_codes:
        req_name = board_name if len(multi_codes) == 1 else None
        meta = resolve_board_for_roles(
            db,
            kind,
            req_bc,
            board_code_source=src,
            board_name=req_name,
        )
        if not meta:
            missing_codes.append(req_bc)
            continue
        cc = _norm_code(meta.get("board_code"))
        if cc and cc not in seen_canonical:
            seen_canonical.add(cc)
            resolved_boards.append(meta)

    canonical_codes = [_norm_code(b["board_code"]) for b in resolved_boards]
    multi_mode = len(canonical_codes) > 1 or len(multi_codes) > 1
    code = (
        ",".join(canonical_codes)
        if len(canonical_codes) > 1
        else (canonical_codes[0] if canonical_codes else (multi_codes[0] if multi_codes else _norm_code(board_code)))
    )

    if len(canonical_codes) > 1:
        display_name = f"已选 {len(canonical_codes)} 个板块"
    elif resolved_boards:
        display_name = resolved_boards[0].get("board_name") or canonical_codes[0]
    else:
        display_name = board_name or code

    board_meta: Dict[str, Any] = {
        "board_code": code,
        "board_name": display_name,
        "board_kind": kind,
        "board_code_source": src,
        "multi_boards": multi_mode,
        "selected_board_codes": list(canonical_codes),
        "board_count": len(canonical_codes),
        "missing_codes": list(missing_codes),
        "roles_items": [],
    }

    # 单板详情：仅取斜率/环境/股数，不再重复算角色（include_roles=False）
    if not multi_mode and canonical_codes:
        try:
            from backend_api.utils.industry_board_query import (
                fetch_concept_board_detail,
                fetch_industry_board_detail,
            )

            detail_fn = (
                fetch_concept_board_detail
                if kind == "concept"
                else fetch_industry_board_detail
            )
            detail = detail_fn(
                db,
                canonical_codes[0],
                board_code_source=src,
                board_name=display_name,
                include_roles=False,
                compute_slope_if_missing=True,
            )
            if detail:
                board_meta.update(
                    {
                        "board_name": detail.get("board_name") or board_meta["board_name"],
                        "sector_slope": detail.get("sector_slope"),
                        "board_env": detail.get("board_env"),
                        "board_env_label": detail.get("board_env_label"),
                        "board_weak": detail.get("board_weak"),
                        "board_strong": detail.get("board_strong"),
                        "stock_count": detail.get("stock_count")
                        or detail.get("member_count"),
                    }
                )
        except Exception as e:
            logger.warning("board detail load failed: %s", e)
            try:
                db.rollback()
            except Exception:
                pass

    # 批量取成分并集 + 批量算角色（整批仅 1 次 MAX(trade_date) 与行情查询）
    codes: List[str] = []
    names: Dict[str, str] = {}
    boards_by_code: Dict[str, List[Dict[str, str]]] = {}
    name_by_canonical = {
        _norm_code(b["board_code"]): str(b.get("board_name") or b["board_code"])
        for b in resolved_boards
    }

    if canonical_codes:
        cons_by_board = list_boards_constituent_codes_batch(db, kind, canonical_codes)
        for cc in canonical_codes:
            bn = name_by_canonical.get(cc) or cc
            for row_c in cons_by_board.get(cc) or []:
                c = _norm_code(row_c.get("code"))
                if not c:
                    continue
                if c not in names:
                    codes.append(c)
                if row_c.get("name"):
                    names[c] = str(row_c["name"])
                elif c not in names:
                    names[c] = ""
                blist = boards_by_code.setdefault(c, [])
                if not any(x.get("board_code") == cc for x in blist):
                    blist.append({"board_code": cc, "board_name": bn})

    if len(codes) > max_members:
        raise BoardSignalsLimitError(
            f"所选板块成分股去重并集共 {len(codes)} 只，超过单次全成分上限 {max_members} 只；"
            "请缩小板块范围，或改用「龙头中军」模块聚焦核心标的"
        )

    role_maps: List[Dict[str, Any]] = []
    if canonical_codes:
        try:
            roles_batch = fetch_boards_roles_batch(
                db,
                board_type=kind,
                board_codes=canonical_codes,
                board_code_source=src,
                board_names=name_by_canonical,
            )
            roles_items = list(roles_batch.get("items") or [])
            board_meta["roles_items"] = roles_items
            for ext in roles_items:
                role_maps.append(_role_tag_map_from_extracted(ext))
            if not multi_mode and roles_items:
                board_meta["leaders"] = list(roles_items[0].get("leaders") or [])
                board_meta["mids"] = list(roles_items[0].get("mids") or [])
        except Exception as e:
            logger.warning("board signals batch roles failed: %s", e)
            try:
                db.rollback()
            except Exception:
                pass
    role_map = _merge_role_tag_maps(*role_maps)
    board_meta["stock_count"] = len(codes)
    board_meta["gates_by_code"] = (
        _load_board_gates_by_code(
            db,
            board_kind=kind,
            board_code_source=src,
            board_codes=canonical_codes,
        )
        if include_gates and canonical_codes
        else {}
    )

    errors: Dict[str, str] = {}
    if missing_codes:
        errors["boards"] = f"以下板块未解析到有效成分，已跳过：{', '.join(missing_codes[:10])}" + (
            f" 等 {len(missing_codes)} 个" if len(missing_codes) > 10 else ""
        )
    raw: Dict[str, Any] = {}

    def _safe(name: str, fn):
        try:
            return name, fn(), None
        except Exception as e:
            logger.exception("board signal strategy %s failed", name)
            return name, None, str(e)

    code_set = set(codes)
    strat_tasks: List[Tuple[str, Any]] = []
    if "gms" in wanted and codes:
        strat_tasks.append(("gms", lambda s: _run_gms(s, codes)))
    if "urt" in wanted and codes:
        strat_tasks.append(("urt", lambda s: _run_urt(s, codes)))
    if "sbbr" in wanted and codes:
        strat_tasks.append(("sbbr", lambda s: _run_sbbr(s, codes)))
    if "rpe" in wanted and canonical_codes:
        strat_tasks.append(
            (
                "rpe",
                lambda s: _run_rpe(
                    s,
                    board_codes=canonical_codes,
                    board_kind=kind,
                    min_max_results=max(5000, len(codes) * 2),
                ),
            )
        )

    use_conc, max_workers = _board_analysis_concurrency_config(concurrent)
    if use_conc and len(strat_tasks) > 1 and max_workers > 1:
        from backend_api.database import SessionLocal

        def _run_isolated(name: str, fn):
            sess = SessionLocal()
            try:
                return name, fn(sess), None
            except Exception as e:
                logger.exception("board signal strategy %s failed", name)
                try:
                    sess.rollback()
                except Exception:
                    pass
                return name, None, str(e)
            finally:
                try:
                    sess.close()
                except Exception:
                    pass

        with ThreadPoolExecutor(max_workers=min(max_workers, len(strat_tasks))) as ex:
            futs = [ex.submit(_run_isolated, n, fn) for n, fn in strat_tasks]
            for fut in as_completed(futs):
                n, r, err = fut.result()
                if err:
                    errors[n] = err
                    if n == "sbbr":
                        raw["sbbr_entry"] = []
                        raw["sbbr_watch"] = []
                    else:
                        raw[n] = []
                elif n == "sbbr":
                    entry, watch = r or ([], [])
                    raw["sbbr_entry"] = entry
                    raw["sbbr_watch"] = watch
                elif n == "rpe":
                    rows = list(r or [])
                    if code_set:
                        rows = [x for x in rows if _item_code(x) in code_set]
                    raw["rpe"] = rows
                else:
                    raw[n] = r or []
    else:
        for n, fn in strat_tasks:
            name_out, r, err = _safe(n, lambda _fn=fn: _fn(db))
            if err:
                errors[name_out] = err
                if name_out == "sbbr":
                    raw["sbbr_entry"] = []
                    raw["sbbr_watch"] = []
                else:
                    raw[name_out] = []
            elif name_out == "sbbr":
                entry, watch = r or ([], [])
                raw["sbbr_entry"] = entry
                raw["sbbr_watch"] = watch
            elif name_out == "rpe":
                rows = list(r or [])
                if code_set:
                    rows = [x for x in rows if _item_code(x) in code_set]
                raw["rpe"] = rows
            else:
                raw[name_out] = r or []

    # 命中代码批量 Fib/Pivot
    hit_codes: List[str] = []
    for key in ("gms", "urt", "rpe"):
        for row in raw.get(key) or []:
            c = _item_code(row)
            if c:
                hit_codes.append(c)
    for row in (raw.get("sbbr_entry") or []) + (raw.get("sbbr_watch") or []):
        c = _item_code(row)
        if c:
            hit_codes.append(c)
    hit_codes = sorted(set(hit_codes))
    bars = batch_load_ohlc_bars(db, hit_codes, lookback=OHLC_LOOKBACK)
    last_closes = {
        c: float(bars[c][-1]["close"])
        for c in bars
        if bars[c] and bars[c][-1].get("close") is not None
    }
    kde_by: Dict[str, Dict[str, Any]] = {}
    for key in ("gms", "urt", "rpe"):
        for row in raw.get(key) or []:
            c = _item_code(row)
            if not c or c in kde_by:
                continue
            st = row.get("structure") if isinstance(row.get("structure"), dict) else {}
            kde_by[c] = {
                "support": row.get("nearest_support") or st.get("nearest_support"),
                "resistance": row.get("nearest_resistance") or st.get("nearest_resistance"),
                "supports": row.get("supports") or st.get("supports"),
                "resistances": row.get("resistances") or st.get("resistances"),
            }
    for row in (raw.get("sbbr_entry") or []) + (raw.get("sbbr_watch") or []):
        c = _item_code(row)
        if not c or c in kde_by:
            continue
        st = row.get("structure") if isinstance(row.get("structure"), dict) else {}
        kde_by[c] = {
            "support": row.get("nearest_support") or st.get("nearest_support"),
            "resistance": row.get("nearest_resistance") or st.get("nearest_resistance"),
            "supports": row.get("supports") or st.get("supports"),
            "resistances": row.get("resistances") or st.get("resistances"),
        }
    ref_by = attach_reference_levels_batch(
        bars, last_close_by_code=last_closes, kde_by_code=kde_by
    )

    enrich_kw = dict(
        names=names,
        ref_by_code=ref_by,
        role_by_code=role_map,
        last_close_by_code=last_closes,
    )
    strategies_out: Dict[str, Any] = {}
    if "gms" in wanted:
        items = _attach_board_membership(
            _enrich_items("gms", raw.get("gms") or [], **enrich_kw),
            boards_by_code,
        )
        strategies_out["gms"] = {"total": len(items), "items": items}
    if "urt" in wanted:
        items = _attach_board_membership(
            _enrich_items("urt", raw.get("urt") or [], **enrich_kw),
            boards_by_code,
        )
        strategies_out["urt"] = {"total": len(items), "items": items}
    if "sbbr" in wanted:
        entry = _attach_board_membership(
            _enrich_items("sbbr", raw.get("sbbr_entry") or [], **enrich_kw),
            boards_by_code,
        )
        watch = _attach_board_membership(
            _enrich_items("sbbr", raw.get("sbbr_watch") or [], **enrich_kw),
            boards_by_code,
        )
        strategies_out["sbbr"] = {
            "total": len(entry),
            "items": entry,
            "watch_total": len(watch),
            "watch_items": watch,
        }
    if "rpe" in wanted:
        items = _attach_board_membership(
            _enrich_items("rpe", raw.get("rpe") or [], **enrich_kw),
            boards_by_code,
        )
        strategies_out["rpe"] = {"total": len(items), "items": items}

    # 单板：附加板块指数箱体震荡压力/支撑（形态引擎）
    if not multi_mode and multi_codes:
        box = _board_index_range_box(db, board_kind=kind, board_code=multi_codes[0])
        if box:
            board_meta["range_box"] = box
            board_meta["box_support"] = box.get("box_low")
            board_meta["box_resistance"] = box.get("box_high")

    return {
        "board": board_meta,
        "member_count": len(codes),
        "strategies": strategies_out,
        "errors": errors,
        "asof": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }


def _hit_index(rows: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """code → 命中行（后者覆盖前者）。"""
    out: Dict[str, Dict[str, Any]] = {}
    for r in rows or []:
        c = _item_code(r)
        if c:
            out[c] = r
    return out


def _slim_reference_levels(ref: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """列表展示用精简 reference_levels（去掉 bins/zigzag 大数组）。"""
    if not isinstance(ref, dict):
        return None
    vp = ref.get("volume_profile") if isinstance(ref.get("volume_profile"), dict) else {}
    cam = ref.get("camarilla") if isinstance(ref.get("camarilla"), dict) else {}
    atrp = ref.get("atr_pivot") if isinstance(ref.get("atr_pivot"), dict) else {}
    fib = ref.get("fibonacci") if isinstance(ref.get("fibonacci"), dict) else {}
    conf = ref.get("confluence_zones") if isinstance(ref.get("confluence_zones"), dict) else {}
    return {
        "ok": bool(ref.get("ok")),
        "last_close": ref.get("last_close"),
        "nearest_fib_support": ref.get("nearest_fib_support"),
        "nearest_fib_resistance": ref.get("nearest_fib_resistance"),
        "nearest_pivot_support": ref.get("nearest_pivot_support"),
        "nearest_pivot_resistance": ref.get("nearest_pivot_resistance"),
        "nearest_cam_support": ref.get("nearest_cam_support") or cam.get("nearest_support"),
        "nearest_cam_resistance": ref.get("nearest_cam_resistance")
        or cam.get("nearest_resistance"),
        "nearest_vp_support": ref.get("nearest_vp_support") or vp.get("nearest_support"),
        "nearest_vp_resistance": ref.get("nearest_vp_resistance")
        or vp.get("nearest_resistance"),
        "nearest_confluence_support": ref.get("nearest_confluence_support"),
        "nearest_confluence_resistance": ref.get("nearest_confluence_resistance"),
        "volume_profile": {
            "ok": bool(vp.get("ok")),
            "poc": vp.get("poc"),
            "val": vp.get("val"),
            "vah": vp.get("vah"),
            "nearest_support": vp.get("nearest_support"),
            "nearest_resistance": vp.get("nearest_resistance"),
        },
        "camarilla": {
            "nearest_support": cam.get("nearest_support"),
            "nearest_resistance": cam.get("nearest_resistance"),
            "R1": cam.get("R1"),
            "S1": cam.get("S1"),
        },
        "atr_pivot": {
            "atr": atrp.get("atr"),
            "R1": atrp.get("R1"),
            "S1": atrp.get("S1"),
        },
        "fibonacci": {
            "anchor_method": fib.get("anchor_method"),
            "swing_high": fib.get("swing_high"),
            "swing_low": fib.get("swing_low"),
            "swing_high_date": fib.get("swing_high_date"),
            "swing_low_date": fib.get("swing_low_date"),
            "direction": fib.get("direction"),
            "bar_span": fib.get("bar_span"),
        },
        "confluence_zones": {
            "ok": bool(conf.get("ok")),
            "nearest_support_zone": conf.get("nearest_support_zone"),
            "nearest_resistance_zone": conf.get("nearest_resistance_zone"),
        },
    }


def _levels_for_codes(
    db: Session,
    codes: Sequence[str],
) -> Dict[str, Dict[str, Any]]:
    """批量：收盘价 + KDE 最近支撑/压力 + Fib/Cam/VP/共振参考价。"""
    uniq = sorted({_norm_code(c) for c in codes if _norm_code(c)})
    if not uniq:
        return {}
    # KDE 初始回看约 60；经典/共振用同窗
    lb = max(OHLC_LOOKBACK, 260)
    bars_by = batch_load_ohlc_bars(db, uniq, lookback=lb)
    last_closes: Dict[str, float] = {}
    kde_by: Dict[str, Dict[str, Any]] = {}
    try:
        from backend_core.strategies.gms.structure_levels import compute_structure_levels
    except Exception:
        compute_structure_levels = None  # type: ignore

    # 多票时限制 KDE 扩窗，控制「全部」查询耗时
    kde_cfg = {
        "kde_lookback_days": 60,
        "kde_lookback_initial": 60,
        "kde_lookback_step": 250,
        "kde_lookback_max": 250 if len(uniq) > 40 else 500,
        "kde_base_factor": 1.0,
        "kde_grid_points": 160 if len(uniq) > 40 else 200,
    }

    for c, bars in bars_by.items():
        if not bars:
            continue
        try:
            lc = float(bars[-1]["close"])
        except (TypeError, ValueError, KeyError):
            continue
        if lc <= 0:
            continue
        last_closes[c] = round(lc, 2)
        if compute_structure_levels is None:
            continue
        try:
            bars_desc = list(reversed(bars))
            st = compute_structure_levels(bars_desc, kde_cfg, price=lc)
            kde_by[c] = {
                "support": st.get("nearest_support"),
                "resistance": st.get("nearest_resistance"),
                "supports": st.get("support_levels") or [],
                "resistances": st.get("resistance_levels") or [],
                "kde_ok": st.get("kde_ok"),
                "kde_reason": st.get("kde_reason"),
                "kde_multi_windows": st.get("kde_multi_windows"),
            }
        except Exception as e:
            logger.debug("kde for %s skip: %s", c, e)

    ref_by = attach_reference_levels_batch(
        bars_by, last_close_by_code=last_closes, kde_by_code=kde_by
    )
    out: Dict[str, Dict[str, Any]] = {}
    for c in uniq:
        kde = kde_by.get(c) or {}
        ref = _slim_reference_levels(ref_by.get(c))
        out[c] = {
            "last_close": last_closes.get(c),
            "kde_support": kde.get("support"),
            "kde_resistance": kde.get("resistance"),
            "kde_ok": kde.get("kde_ok"),
            "reference_levels": ref,
        }
    return out


def _rpe_z_score(row: Optional[Dict[str, Any]]) -> Optional[float]:
    if not row:
        return None
    for k in ("z_score", "zscore", "relative_z"):
        v = row.get(k)
        if v is None or v == "":
            continue
        try:
            return float(v)
        except (TypeError, ValueError):
            continue
    return None


def _rpe_signal_flags(row: Optional[Dict[str, Any]]) -> Tuple[bool, bool]:
    """解析 RPE 领涨/补涨。返回 (is_lead, is_catch_up)。"""
    raw = str((row or {}).get("signal_type") or "").strip()
    sig = raw.lower()
    is_lead = ("领涨" in raw) or sig in ("lead", "leading", "rpe_lead")
    is_catch = ("补涨" in raw) or sig in ("catch_up", "catchup", "rpe_catch_up")
    return is_lead, is_catch


def _rpe_hit_label(row: Dict[str, Any]) -> str:
    """RPE 展示标签：按 signal_type 区分领涨/补涨。

    watch_only 只表示「仅观察」（补涨被结构/流动性过滤，或领涨默认不交易），
    不能单独当成领涨。Z≤z_catch_up 的补涨观察曾被误标为「领涨观察」。
    """
    raw = str(row.get("signal_type") or "").strip()
    is_lead, is_catch = _rpe_signal_flags(row)
    watch = bool(row.get("watch_only"))
    entry = bool(row.get("entry_signal"))
    if is_lead:
        return "领涨观察"
    if is_catch:
        return "补涨观察" if watch and not entry else "补涨"
    if watch:
        z = _rpe_z_score(row)
        if z is not None and z < 0:
            return "补涨观察"
        return "领涨观察"
    if entry:
        return "补涨"
    return raw or "RPE"


def _strategy_hit_cell(
    strategy: str,
    row: Optional[Dict[str, Any]],
    *,
    watch_row: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """单策略命中单元格。"""
    kind = (strategy or "").strip().lower()
    if kind == "sbbr":
        if row:
            return {
                "hit": True,
                "kind": "entry",
                "label": "入场",
                "detail": row,
            }
        if watch_row:
            return {
                "hit": True,
                "kind": "watch",
                "label": "筑底",
                "detail": watch_row,
            }
        return {"hit": False, "kind": None, "label": "--", "detail": None}
    if not row:
        return {"hit": False, "kind": None, "label": "--", "detail": None}
    if kind == "gms":
        label = row.get("buy_type") or (
            "左侧" if row.get("left_buy_signal") else "右侧" if row.get("right_buy_signal") else "GMS"
        )
        return {"hit": True, "kind": "signal", "label": str(label), "detail": row}
    if kind == "urt":
        return {"hit": True, "kind": "buy", "label": "买点", "detail": row}
    if kind == "rpe":
        sig = str(row.get("signal_type") or "").lower()
        label = _rpe_hit_label(row)
        return {"hit": True, "kind": sig or "signal", "label": label, "detail": row}
    return {"hit": True, "kind": "signal", "label": kind.upper(), "detail": row}


def _is_all_boards_code(board_code: Any) -> bool:
    s = str(board_code or "").strip().lower()
    return s in ("all", "*", "__all__", "全部")


def _list_boards_for_kind(
    db: Session,
    *,
    board_kind: str,
    board_code_source: str = "tonghuashun",
) -> List[Dict[str, Any]]:
    """列出行业/概念板目录（同花顺默认）。"""
    kind = "concept" if board_kind == "concept" else "industry"
    src = board_code_source or "tonghuashun"
    if kind == "concept":
        from backend_api.utils.industry_board_query import fetch_concept_board_catalog

        rows = fetch_concept_board_catalog(db, board_code_source=src) or []
    else:
        from backend_api.utils.industry_board_query import fetch_industry_board_catalog

        rows = fetch_industry_board_catalog(db, board_code_source=src) or []
    out: List[Dict[str, Any]] = []
    for b in rows:
        if not isinstance(b, dict):
            continue
        bc = _norm_code(b.get("board_code"))
        if not bc:
            continue
        out.append(
            {
                "board_code": bc,
                "board_name": b.get("board_name") or bc,
                "board_code_source": b.get("board_code_source") or src,
            }
        )
    return out


def _merge_role_row(
    by_code: Dict[str, Dict[str, Any]],
    x: Dict[str, Any],
    *,
    board_code: str,
    board_name: str,
) -> None:
    """跨板合并角色股：龙头优先于中军，同角色取更高综合分，并累计所属板块。"""
    c = _norm_code(x.get("code"))
    if not c:
        return
    board_tag = {
        "board_code": board_code,
        "board_name": board_name,
        "board_role": x.get("board_role"),
        "board_role_label": x.get("board_role_label"),
    }
    prev = by_code.get(c)
    if prev is None:
        row = dict(x)
        row["code"] = c
        row["boards"] = [board_tag]
        by_code[c] = row
        return
    boards = list(prev.get("boards") or [])
    if not any(b.get("board_code") == board_code for b in boards):
        boards.append(board_tag)
    prev["boards"] = boards

    def _role_rank(role: Any) -> int:
        return 0 if role == "leader" else 1 if role == "mid" else 2

    prev_role = prev.get("board_role")
    new_role = x.get("board_role")
    take_new = False
    if _role_rank(new_role) < _role_rank(prev_role):
        take_new = True
    elif new_role == prev_role and float(x.get("board_role_score") or 0) > float(
        prev.get("board_role_score") or 0
    ):
        take_new = True
    if take_new:
        for k in (
            "board_role",
            "board_role_label",
            "board_role_score",
            "role_reason",
            "name",
            "change_percent",
            "current_price",
            "is_limit_up",
            "appear_days",
            "window_days",
            "leader_days",
            "mid_days",
            "last_role_date",
        ):
            if x.get(k) is not None:
                prev[k] = x.get(k)


def _compute_nearest_level_metrics(
    price: Optional[float],
    kde_support: Any,
    kde_resistance: Any,
    ref: Optional[Dict[str, Any]],
    *,
    box_support: Any = None,
    box_resistance: Any = None,
) -> Dict[str, Any]:
    """统一计算最近支撑/压力、来源（共振/KDE/个股箱体）及相对 price_for_distance 的空间%。

    注：龙头中军不传 box_*，保持 共振 → KDE；板块分析传入个股箱体，走 共振 → KDE → 箱体。
    """
    p = _f_num(price)
    ref_d = ref if isinstance(ref, dict) else {}
    conf = ref_d.get("confluence_zones") if isinstance(ref_d.get("confluence_zones"), dict) else {}
    conf_s = _f_num(
        ref_d.get("nearest_confluence_support")
        or (conf.get("nearest_support_zone") or {}).get("center")
    )
    conf_r = _f_num(
        ref_d.get("nearest_confluence_resistance")
        or (conf.get("nearest_resistance_zone") or {}).get("center")
    )
    ks = _f_num(kde_support)
    kr = _f_num(kde_resistance)
    bs = _f_num(box_support)
    br = _f_num(box_resistance)

    if conf_s is not None:
        sup_val, sup_src = conf_s, "共振"
    elif ks is not None:
        sup_val, sup_src = ks, "KDE"
    elif bs is not None:
        sup_val, sup_src = bs, "箱体"
    else:
        sup_val, sup_src = None, None

    if conf_r is not None:
        res_val, res_src = conf_r, "共振"
    elif kr is not None:
        res_val, res_src = kr, "KDE"
    elif br is not None:
        res_val, res_src = br, "箱体"
    else:
        res_val, res_src = None, None

    sup_dist = None
    res_dist = None
    if p is not None and p > 0:
        if sup_val is not None:
            sup_dist = round((sup_val - p) / p * 100.0, 2)
        if res_val is not None:
            res_dist = round((res_val - p) / p * 100.0, 2)

    return {
        "nearest_support_val": round(sup_val, 2) if sup_val is not None else None,
        "nearest_support_src": sup_src,
        "nearest_support_dist_pct": sup_dist,
        "nearest_resistance_val": round(res_val, 2) if res_val is not None else None,
        "nearest_resistance_src": res_src,
        "nearest_resistance_dist_pct": res_dist,
    }


def _concurrency_config(override: Optional[bool] = None) -> Tuple[bool, int]:
    """受控并发开关与最大 worker 数（保护默认 DB 连接池）。"""
    if override is not None:
        enabled = bool(override)
    else:
        raw = str(os.getenv("LEADER_MID_CONCURRENCY_ENABLED", "1")).strip().lower()
        enabled = raw not in ("0", "false", "no", "off")
    try:
        workers = int(os.getenv("LEADER_MID_MAX_WORKERS", "2"))
    except (TypeError, ValueError):
        workers = 2
    workers = max(1, min(3, workers))
    return enabled, workers


def collect_leader_mid_strategy_hits(
    db: Session,
    *,
    board_kind: str,
    board_code: str = "",
    board_codes: Optional[Sequence[str]] = None,
    board_code_source: str = "tonghuashun",
    board_name: Optional[str] = None,
    strategies: Optional[Sequence[str]] = None,
    include_levels: bool = True,
    concurrent: Optional[bool] = None,
    role_mode: str = "today",
) -> Dict[str, Any]:
    """板块龙头+中军子集 × 四策略是否命中（不跑全成分）。

    - board_codes：多板代码列表（优先）
    - board_code=all / __all__ / 全部：该类型下全部板块
    - 否则单板 board_code
    - role_mode：today（当日短线实时现算，默认）| recent_5d（近 5 日主线核心只读回溯）
    """
    kind = "concept" if (board_kind or "").strip().lower() == "concept" else "industry"
    mode = "recent_5d" if str(role_mode or "").strip().lower() == "recent_5d" else "today"
    multi_codes = [
        _norm_code(c)
        for c in (board_codes or [])
        if c and not _is_all_boards_code(c)
    ]
    # 去重保序
    seen_bc: set = set()
    multi_codes = [c for c in multi_codes if c and not (c in seen_bc or seen_bc.add(c))]
    all_mode = (not multi_codes) and _is_all_boards_code(board_code)
    multi_mode = bool(multi_codes) or all_mode
    code = (
        "all"
        if all_mode
        else (",".join(multi_codes) if len(multi_codes) > 1 else (multi_codes[0] if multi_codes else _norm_code(board_code)))
    )
    wanted = [
        s.strip().lower()
        for s in (strategies or STRATEGY_KEYS)
        if s and s.strip().lower() in STRATEGY_KEYS
    ]
    if not wanted:
        wanted = list(STRATEGY_KEYS)

    from backend_core.board_roles.service import (
        extract_leader_mid_from_payload,
        fetch_board_roles_payload,
        fetch_boards_roles_batch,
        fetch_boards_roles_recent_batch,
    )

    if all_mode:
        display_name = "全部"
    elif len(multi_codes) > 1:
        display_name = f"已选 {len(multi_codes)} 个板块"
    elif multi_codes:
        display_name = board_name or multi_codes[0]
    else:
        display_name = board_name or code

    board_meta: Dict[str, Any] = {
        "board_code": code,
        "board_name": display_name,
        "board_kind": kind,
        "board_code_source": board_code_source,
        "role_mode": mode,
        "window_dates": [],
        "all_boards": all_mode,
        "multi_boards": multi_mode,
        "selected_board_codes": list(multi_codes) if multi_codes else ([] if all_mode else [code]),
        "board_count": 0,
        "leaders": [],
        "mids": [],
        "board_change_percent_est": None,
    }
    role_by_code: Dict[str, Dict[str, Any]] = {}
    rpe_board_codes: List[str] = []
    leader_n = 0
    mid_n = 0

    def _ingest_extracted(extracted: Dict[str, Any], *, bc: str, bn: str) -> None:
        nonlocal leader_n, mid_n
        leaders = list(extracted.get("leaders") or [])
        mids = list(extracted.get("mids") or [])
        leader_n += len(leaders)
        mid_n += len(mids)
        for x in leaders + mids:
            _merge_role_row(role_by_code, x, board_code=bc, board_name=bn)

    try:
        if multi_mode:
            if all_mode:
                boards = _list_boards_for_kind(
                    db,
                    board_kind=kind,
                    board_code_source=board_code_source or "tonghuashun",
                )
            else:
                # 多选：按代码拉取；名称尽量用目录补齐
                catalog = {
                    b["board_code"]: b
                    for b in _list_boards_for_kind(
                        db,
                        board_kind=kind,
                        board_code_source=board_code_source or "tonghuashun",
                    )
                }
                boards = []
                for bc in multi_codes:
                    meta_b = catalog.get(bc) or {}
                    boards.append(
                        {
                            "board_code": bc,
                            "board_name": meta_b.get("board_name") or bc,
                            "board_code_source": meta_b.get("board_code_source")
                            or board_code_source
                            or "tonghuashun",
                        }
                    )
            board_meta["board_count"] = len(boards)
            board_meta["selected_board_codes"] = [b["board_code"] for b in boards]
            batch_codes = [b["board_code"] for b in boards]
            batch_names = {
                b["board_code"]: str(b.get("board_name") or b["board_code"])
                for b in boards
            }
            batch_res = (
                fetch_boards_roles_recent_batch(
                    db,
                    board_type=kind,
                    board_codes=batch_codes,
                    board_code_source=board_code_source or "tonghuashun",
                    board_names=batch_names,
                    lookback_days=5,
                )
                if mode == "recent_5d"
                else fetch_boards_roles_batch(
                    db,
                    board_type=kind,
                    board_codes=batch_codes,
                    board_code_source=board_code_source or "tonghuashun",
                    board_names=batch_names,
                )
            )
            if batch_res.get("window_dates"):
                board_meta["window_dates"] = list(batch_res["window_dates"])
            board_est_by_code: Dict[str, Any] = {}
            for extracted in batch_res.get("items") or []:
                bc = _norm_code(
                    extracted.get("board_code") or extracted.get("requested_board_code")
                )
                bn = str(
                    extracted.get("board_name")
                    or batch_names.get(bc)
                    or bc
                )
                if extracted.get("board_change_percent_est") is not None:
                    board_est_by_code[bc] = extracted.get("board_change_percent_est")
                if extracted.get("leaders") or extracted.get("mids"):
                    rpe_board_codes.append(bc)
                _ingest_extracted(extracted, bc=bc, bn=bn)
            board_meta["board_change_percent_est_map"] = board_est_by_code
            board_meta["leaders"] = [
                x for x in role_by_code.values() if x.get("board_role") == "leader"
            ]
            board_meta["mids"] = [
                x for x in role_by_code.values() if x.get("board_role") == "mid"
            ]
            if len(boards) == 1 and not all_mode:
                board_meta["board_name"] = boards[0].get("board_name") or boards[0]["board_code"]
                board_meta["board_code"] = boards[0]["board_code"]
                if boards[0]["board_code"] in board_est_by_code:
                    board_meta["board_change_percent_est"] = board_est_by_code[
                        boards[0]["board_code"]
                    ]
        else:
            if mode == "recent_5d":
                batch_single = fetch_boards_roles_recent_batch(
                    db,
                    board_type=kind,
                    board_codes=[code],
                    board_code_source=board_code_source or "tonghuashun",
                    board_names={code: board_name} if board_name else None,
                    lookback_days=5,
                )
                if batch_single.get("window_dates"):
                    board_meta["window_dates"] = list(batch_single["window_dates"])
                extracted = (batch_single.get("items") or [{}])[0]
            else:
                payload = fetch_board_roles_payload(
                    db,
                    board_type=kind,
                    board_code=code,
                    board_code_source=board_code_source or "tonghuashun",
                    board_name=board_name,
                )
                extracted = extract_leader_mid_from_payload(payload or {})
            leaders = list(extracted.get("leaders") or [])
            mids = list(extracted.get("mids") or [])
            board_meta.update(
                {
                    "board_code": extracted.get("board_code") or code,
                    "board_name": extracted.get("board_name") or board_meta["board_name"],
                    "board_code_source": extracted.get("board_code_source")
                    or board_code_source,
                    "board_change_percent_est": extracted.get(
                        "board_change_percent_est"
                    ),
                    "board_count": 1,
                    "selected_board_codes": [
                        extracted.get("board_code") or code
                    ],
                    "leaders": leaders,
                    "mids": mids,
                }
            )
            bn = str(board_meta["board_name"])
            bc = str(board_meta["board_code"])
            rpe_board_codes = [bc]
            _ingest_extracted(extracted, bc=bc, bn=bn)
            leader_n = len(leaders)
            mid_n = len(mids)
    except Exception as e:
        logger.warning("leader/mid roles load failed: %s", e)
        try:
            db.rollback()
        except Exception:
            pass

    # 龙头在前、中军在后
    role_rows = sorted(
        role_by_code.values(),
        key=lambda x: (
            0 if x.get("board_role") == "leader" else 1,
            -float(x.get("board_role_score") or 0),
            str(x.get("code") or ""),
        ),
    )
    codes = [_norm_code(x.get("code")) for x in role_rows if x.get("code")]
    names = {
        _norm_code(x.get("code")): str(x.get("name") or "")
        for x in role_rows
        if x.get("code")
    }
    code_set = set(codes)

    errors: Dict[str, str] = {}
    hit_maps: Dict[str, Dict[str, Dict[str, Any]]] = {
        "gms": {},
        "urt": {},
        "sbbr_entry": {},
        "sbbr_watch": {},
        "rpe": {},
    }

    def _safe(name: str, fn):
        try:
            return name, fn(), None
        except Exception as e:
            logger.exception("leader-mid strategy %s failed", name)
            return name, None, str(e)

    levels_by: Dict[str, Dict[str, Any]] = {}
    if codes:
        boards_for_rpe = rpe_board_codes or ([code] if not all_mode else [])
        tasks: List[Tuple[str, Any]] = []
        if "rpe" in wanted and boards_for_rpe:
            tasks.append(
                (
                    "rpe",
                    lambda s: _run_rpe(
                        s,
                        board_codes=boards_for_rpe,
                        board_kind=kind,
                        target_codes=codes,
                    ),
                )
            )
        if "sbbr" in wanted:
            tasks.append(("sbbr", lambda s: _run_sbbr(s, codes)))
        if "gms" in wanted:
            tasks.append(("gms", lambda s: _run_gms(s, codes)))
        if "urt" in wanted:
            tasks.append(("urt", lambda s: _run_urt(s, codes)))
        if include_levels:
            tasks.append(("levels", lambda s: _levels_for_codes(s, codes)))

        use_conc, max_workers = _concurrency_config(concurrent)
        if use_conc and len(tasks) > 1 and max_workers > 1:
            from backend_api.database import SessionLocal

            def _run_isolated(name: str, fn):
                sess = SessionLocal()
                try:
                    return name, fn(sess), None
                except Exception as e:
                    logger.exception("leader-mid task %s failed", name)
                    try:
                        sess.rollback()
                    except Exception:
                        pass
                    return name, None, str(e)
                finally:
                    try:
                        sess.close()
                    except Exception:
                        pass

            with ThreadPoolExecutor(max_workers=min(max_workers, len(tasks))) as ex:
                futs = [ex.submit(_run_isolated, n, fn) for n, fn in tasks]
                for fut in as_completed(futs):
                    n, r, err = fut.result()
                    if err:
                        errors[n] = err
                    elif n == "sbbr":
                        entry, watch = r or ([], [])
                        hit_maps["sbbr_entry"] = _hit_index(entry)
                        hit_maps["sbbr_watch"] = _hit_index(watch)
                    elif n == "rpe":
                        hit_maps["rpe"] = {
                            c: row
                            for c, row in _hit_index(r or []).items()
                            if c in code_set
                        }
                    elif n == "levels":
                        levels_by = r or {}
                    else:
                        hit_maps[n] = _hit_index(r or [])
        else:
            for n, fn in tasks:
                name_out, r, err = _safe(n, lambda _fn=fn: _fn(db))
                if err:
                    errors[name_out] = err
                elif name_out == "sbbr":
                    entry, watch = r or ([], [])
                    hit_maps["sbbr_entry"] = _hit_index(entry)
                    hit_maps["sbbr_watch"] = _hit_index(watch)
                elif name_out == "rpe":
                    hit_maps["rpe"] = {
                        c: row
                        for c, row in _hit_index(r or []).items()
                        if c in code_set
                    }
                elif name_out == "levels":
                    levels_by = r or {}
                else:
                    hit_maps[name_out] = _hit_index(r or [])

    items: List[Dict[str, Any]] = []
    for x in role_rows:
        c = _norm_code(x.get("code"))
        hits: Dict[str, Any] = {}
        if "gms" in wanted:
            hits["gms"] = _strategy_hit_cell("gms", hit_maps["gms"].get(c))
        if "urt" in wanted:
            hits["urt"] = _strategy_hit_cell("urt", hit_maps["urt"].get(c))
        if "sbbr" in wanted:
            hits["sbbr"] = _strategy_hit_cell(
                "sbbr",
                hit_maps["sbbr_entry"].get(c),
                watch_row=hit_maps["sbbr_watch"].get(c),
            )
        if "rpe" in wanted:
            hits["rpe"] = _strategy_hit_cell("rpe", hit_maps["rpe"].get(c))
        any_hit = any(bool((hits.get(k) or {}).get("hit")) for k in hits)
        boards = list(x.get("boards") or [])
        lv = levels_by.get(c) or {}
        last_close = _f_num(lv.get("last_close"))
        rt_price = _f_num(x.get("current_price"))
        if last_close is not None and last_close > 0:
            price_for_dist = round(last_close, 2)
            price_source = "daily_close"
        elif rt_price is not None and rt_price > 0:
            price_for_dist = round(rt_price, 2)
            price_source = "realtime_price"
        else:
            price_for_dist = None
            price_source = None
        lv_metrics = _compute_nearest_level_metrics(
            price_for_dist,
            lv.get("kde_support"),
            lv.get("kde_resistance"),
            lv.get("reference_levels"),
        )
        items.append(
            {
                "code": c,
                "name": names.get(c) or x.get("name") or "",
                "board_role": x.get("board_role"),
                "board_role_label": x.get("board_role_label"),
                "board_role_score": x.get("board_role_score"),
                "change_percent": x.get("change_percent"),
                "current_price": rt_price,
                "role_reason": x.get("role_reason") or "",
                "appear_days": x.get("appear_days"),
                "window_days": x.get("window_days"),
                "leader_days": x.get("leader_days"),
                "mid_days": x.get("mid_days"),
                "last_role_date": x.get("last_role_date"),
                "boards": boards,
                "board_labels": "、".join(
                    str(b.get("board_name") or b.get("board_code") or "")
                    for b in boards
                    if b
                ),
                "last_close": lv.get("last_close"),
                "price_for_distance": price_for_dist,
                "price_source": price_source,
                "kde_support": lv.get("kde_support"),
                "kde_resistance": lv.get("kde_resistance"),
                "kde_ok": lv.get("kde_ok"),
                "reference_levels": lv.get("reference_levels"),
                **lv_metrics,
                "hits": hits,
                "any_hit": any_hit,
                "hit_count": sum(1 for k in hits if (hits.get(k) or {}).get("hit")),
            }
        )

    gate_codes = list(
        dict.fromkeys(
            _norm_code(c)
            for c in (rpe_board_codes or board_meta.get("selected_board_codes") or [])
            if _norm_code(c)
        )
    )
    board_meta["gates_by_code"] = (
        _load_board_gates_by_code(
            db,
            board_kind=kind,
            board_code_source=board_code_source or "tonghuashun",
            board_codes=gate_codes,
        )
        if gate_codes
        else {}
    )

    return {
        "board": board_meta,
        "role_count": len(items),
        "leader_count": leader_n if all_mode else len(board_meta.get("leaders") or []),
        "mid_count": mid_n if all_mode else len(board_meta.get("mids") or []),
        "strategies": list(wanted),
        "items": items,
        "errors": errors,
        "asof": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
