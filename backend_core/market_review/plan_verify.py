# -*- coding: utf-8 -*-
"""市场复盘预案验证模块：将 T 日生成的明日/下周/下月个股与后续真实行情对齐。"""

from __future__ import annotations

import json
import logging
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from sqlalchemy import text
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

# ── 初始宽松判定阈值（集中管理，便于后续根据统计结果微调）──────────────────
TRACK_MISS_RET = -3.5           # 可跟踪：T+1 收盘 <= -3.5% 视为未命中
TRACK_HIT_HIGH_PCT = 1.5        # 可跟踪：盘中最高 >= +1.5% 视为有溢价命中
TRACK_SUP_TOLERANCE = 0.99      # 可跟踪：回踩支撑后收盘 >= p_sup * 0.99

ZHAB_BO_MISS_RET = -3.5         # 蓄势突破：T+1 <= -3.5% 未命中
ZHAB_BO_HIT_HIGH_PCT = 2.0      # 蓄势突破：盘中最高 >= +2.0% 命中

ZHAB_SETUP_HIT_RET = -1.5       # 蓄势观察：T+1 >= -1.5% 且未有效破支撑
ZHAB_SETUP_MISS_RET = -4.5      # 蓄势观察：T+1 <= -4.5% 未命中
ZHAB_SETUP_SUP_TOLERANCE = 0.96 # 蓄势观察：允许下影探至 p_sup * 0.96

NO_CHASE_HIT_RET = 1.0          # 不追：T+1 <= +1.0% 视为避坑命中
NO_CHASE_MISS_RET = 7.0         # 不追：T+1 >= +7.0% 视为踏空未命中
NO_CHASE_FADE_CAP = 3.0         # 不追：高开低走且收盘 < +3.0% 视为命中

AVOID_HIT_RET = 1.0             # 回避：T+1 <= +1.0% 视为命中
AVOID_MISS_RET = 5.0            # 回避：T+1 >= +5.0% 视为未命中

BENCHMARK_INDEX_CODE = "000001.SH"  # 上证指数作为基准

BUCKET_LABELS = {
    "track": "可跟踪",
    "zhab_breakout": "蓄势突破",
    "zhab_setup": "蓄势观察",
    "no_chase": "不追",
    "avoid": "回避",
    "sideline": "支线只观察",
}

BUCKET_ORDER = ["track", "zhab_breakout", "zhab_setup", "no_chase", "avoid", "sideline"]

# 同一股票只保留一条：当日涨停「不追」优先于蓄势观察，避免立场互相打架。
_BUCKET_KEEP_RANK = {
    "no_chase": 0,
    "avoid": 1,
    "track": 2,
    "zhab_breakout": 3,
    "zhab_setup": 4,
    "sideline": 5,
}

_TABLE_READY = False


def _f(v: Any) -> Optional[float]:
    if v is None or v == "":
        return None
    try:
        x = float(v)
        if x != x:  # NaN
            return None
        return x
    except (TypeError, ValueError):
        return None


def _norm_code(code: Any) -> str:
    s = str(code or "").strip().upper()
    if not s:
        return ""
    if "." in s:
        s = s.split(".", 1)[0]
    if s.startswith(("SH", "SZ", "BJ")) and len(s) > 6:
        s = s[2:]
    return s.zfill(6) if s.isdigit() and len(s) <= 6 else s


def _as_dict(val: Any) -> Dict[str, Any]:
    if isinstance(val, dict):
        return val
    if isinstance(val, str) and val.strip():
        try:
            parsed = json.loads(val)
            return parsed if isinstance(parsed, dict) else {}
        except Exception:
            return {}
    return {}


def _pct(cur: Optional[float], base: Optional[float]) -> Optional[float]:
    if cur is None or base is None or base <= 0:
        return None
    return round((cur / base - 1.0) * 100.0, 2)


def ensure_verify_table(db: Session, force: bool = False) -> None:
    """幂等创建 market_review_plan_verify 表及索引。"""
    global _TABLE_READY
    if _TABLE_READY and not force:
        return
    db.execute(
        text(
            """
            CREATE TABLE IF NOT EXISTS market_review_plan_verify (
                id                  BIGSERIAL PRIMARY KEY,
                plan_scope          VARCHAR(16) NOT NULL,
                plan_date           VARCHAR(10) NOT NULL,
                period_key          VARCHAR(16),
                season              VARCHAR(32),
                bucket              VARCHAR(24) NOT NULL,
                code                VARCHAR(16) NOT NULL,
                name                VARCHAR(64),
                stance              VARCHAR(32),
                p_sup               DOUBLE PRECISION,
                p_res               DOUBLE PRECISION,
                entry_close         DOUBLE PRECISION,
                eval_date_1         VARCHAR(10),
                ret_1_pct           DOUBLE PRECISION,
                high_1_pct          DOUBLE PRECISION,
                low_1_pct           DOUBLE PRECISION,
                eval_date_3         VARCHAR(10),
                ret_3_pct           DOUBLE PRECISION,
                eval_date_5         VARCHAR(10),
                ret_5_pct           DOUBLE PRECISION,
                bench_ret_1_pct     DOUBLE PRECISION,
                bench_ret_5_pct     DOUBLE PRECISION,
                touched_sup         BOOLEAN,
                touched_res         BOOLEAN,
                outcome             VARCHAR(24) NOT NULL,
                outcome_note        VARCHAR(160),
                updated_at          TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                UNIQUE (plan_scope, plan_date, bucket, code)
            )
            """
        )
    )
    db.execute(
        text(
            """
            CREATE INDEX IF NOT EXISTS idx_mrpv_scope_date
            ON market_review_plan_verify (plan_scope, plan_date)
            """
        )
    )
    db.execute(
        text(
            """
            CREATE INDEX IF NOT EXISTS idx_mrpv_eval_date_1
            ON market_review_plan_verify (plan_scope, eval_date_1)
            """
        )
    )
    db.commit()
    _TABLE_READY = True


def _extract_plan_items(picks: Dict[str, Any]) -> List[Dict[str, Any]]:
    """从 picks 结构中提取所有待验证条目。"""
    items: List[Dict[str, Any]] = []
    if not isinstance(picks, dict):
        return items

    def _add(bucket: str, rows: Any) -> None:
        if not isinstance(rows, list):
            return
        seen = set()
        for r in rows:
            if not isinstance(r, dict):
                continue
            code = _norm_code(r.get("code") or r.get("stock_code"))
            if not code or code in seen:
                continue
            seen.add(code)
            p_sup = _f(r.get("p_sup"))
            if p_sup is None:
                p_sup = _f(r.get("box_low"))
            if p_sup is None:
                p_sup = _f(r.get("zt_mid"))
            p_res = _f(r.get("p_res"))
            if p_res is None:
                p_res = _f(r.get("box_high"))
            items.append(
                {
                    "bucket": bucket,
                    "code": code,
                    "name": str(r.get("name") or r.get("stock_name") or code)[:64],
                    "stance": str(r.get("stance") or r.get("reason") or "")[:32] or None,
                    "p_sup": p_sup,
                    "p_res": p_res,
                }
            )

    _add("track", picks.get("track"))
    _add("no_chase", picks.get("no_chase"))
    _add("sideline", picks.get("sideline"))
    _add("avoid", picks.get("avoid"))
    zhab = picks.get("zhab") if isinstance(picks.get("zhab"), dict) else {}
    _add("zhab_breakout", zhab.get("breakout"))
    _add("zhab_setup", zhab.get("setup"))
    return _dedupe_plan_items(items)


def _bucket_keep_rank(bucket: Any) -> int:
    return int(_BUCKET_KEEP_RANK.get(str(bucket or ""), 99))


def _dedupe_plan_items(items: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """同一代码只留优先级最高的一条。"""
    best: Dict[str, Dict[str, Any]] = {}
    order: List[str] = []
    for it in items:
        code = _norm_code(it.get("code"))
        if not code:
            continue
        prev = best.get(code)
        if prev is None:
            best[code] = it
            order.append(code)
            continue
        if _bucket_keep_rank(it.get("bucket")) < _bucket_keep_rank(prev.get("bucket")):
            best[code] = it
    return [best[c] for c in order]


def unique_verify_items(
    items: Sequence[Dict[str, Any]],
    *,
    key_plan_date: bool = False,
) -> List[Dict[str, Any]]:
    """验证结果按股票去重；周期汇总时按计划日+代码去重。"""
    best: Dict[Any, Dict[str, Any]] = {}
    order: List[Any] = []
    for row in items:
        if not isinstance(row, dict):
            continue
        code = _norm_code(row.get("code"))
        if not code:
            continue
        key: Any = (str(row.get("plan_date") or "")[:10], code) if key_plan_date else code
        prev = best.get(key)
        if prev is None:
            best[key] = row
            order.append(key)
            continue
        if _bucket_keep_rank(row.get("bucket")) < _bucket_keep_rank(prev.get("bucket")):
            best[key] = row
    return [best[k] for k in order]


def _fetch_future_trading_dates(db: Session, plan_date: str, limit: int = 5) -> List[str]:
    rows = db.execute(
        text(
            """
            SELECT DISTINCT date
            FROM historical_quotes
            WHERE date > :d
            ORDER BY date ASC
            LIMIT :lim
            """
        ),
        {"d": plan_date[:10], "lim": max(limit, 1)},
    ).fetchall()
    return [str(r[0])[:10] for r in rows if r and r[0]]


def _fetch_quotes_for_dates(
    db: Session, dates: Sequence[str], codes: Sequence[str]
) -> Dict[Tuple[str, str], Dict[str, Any]]:
    if not dates or not codes:
        return {}
    rows = db.execute(
        text(
            """
            SELECT code, date, open, high, low, close, change_percent
            FROM historical_quotes
            WHERE date = ANY(:dates) AND code = ANY(:codes)
            """
        ),
        {"dates": list(dates), "codes": list(codes)},
    ).fetchall()
    out: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for code, dt, o, h, l, c, chg in rows:
        k = (_norm_code(code), str(dt)[:10])
        out[k] = {
            "open": _f(o),
            "high": _f(h),
            "low": _f(l),
            "close": _f(c),
            "change_percent": _f(chg),
        }
    return out


def _fetch_benchmark_returns(
    db: Session, plan_date: str, eval_dates: Sequence[str]
) -> Dict[str, Optional[float]]:
    if not eval_dates:
        return {}
    try:
        base_row = db.execute(
            text(
                """
                SELECT close
                FROM index_historical_quotes
                WHERE ts_code = :ts
                  AND trade_date <= CAST(:d AS date)
                  AND close IS NOT NULL
                ORDER BY trade_date DESC
                LIMIT 1
                """
            ),
            {"ts": BENCHMARK_INDEX_CODE, "d": plan_date[:10]},
        ).first()
        base_close = _f(base_row[0]) if base_row else None
        if base_close is None or base_close <= 0:
            return {}
        rows = db.execute(
            text(
                """
                SELECT trade_date, close
                FROM index_historical_quotes
                WHERE ts_code = :ts
                  AND trade_date = ANY(CAST(:dates AS date[]))
                  AND close IS NOT NULL
                """
            ),
            {"ts": BENCHMARK_INDEX_CODE, "dates": list(eval_dates)},
        ).fetchall()
        return {str(r[0])[:10]: _pct(_f(r[1]), base_close) for r in rows if r and r[0]}
    except Exception as exc:
        logger.warning("获取基准指数收益率失败 plan_date=%s: %s", plan_date, exc)
        return {}


def _judge_outcome(
    bucket: str,
    q1: Optional[Dict[str, Any]],
    ret_1: Optional[float],
    high_1: Optional[float],
    p_sup: Optional[float],
    p_res: Optional[float],
    bench_1: Optional[float],
) -> Tuple[str, str]:
    """按宽松初始口径判定 T+1 命中结果，返回 (outcome, note)。"""
    if not q1 or ret_1 is None:
        return "pending", "暂无 T+1 行情"

    open_1 = q1.get("open")
    close_1 = q1.get("close")
    low_1 = q1.get("low")
    high_price_1 = q1.get("high")
    touched_sup = bool(p_sup is not None and low_1 is not None and low_1 <= p_sup)
    touched_res = bool(p_res is not None and high_price_1 is not None and high_price_1 >= p_res)

    excess_txt = ""
    if bench_1 is not None:
        ex = ret_1 - bench_1
        excess_txt = f"，超额{ex:+.2f}%"

    if bucket == "track":
        if ret_1 <= TRACK_MISS_RET:
            return "miss", f"T+1 {ret_1:+.2f}% 跌破宽松阈值({TRACK_MISS_RET:+.1f}%){excess_txt}"
        if ret_1 >= 0:
            return "hit", f"T+1 {ret_1:+.2f}% 收涨{excess_txt}"
        if touched_sup and close_1 is not None and p_sup is not None and close_1 >= p_sup * TRACK_SUP_TOLERANCE:
            return "hit", f"T+1 {ret_1:+.2f}%，回踩支撑 {p_sup:.2f} 后企稳{excess_txt}"
        if high_1 is not None and high_1 >= TRACK_HIT_HIGH_PCT:
            return "hit", f"T+1 盘中最高 {high_1:+.2f}%（有溢价机会），收 {ret_1:+.2f}%{excess_txt}"
        return "neutral", f"T+1 小幅震荡 {ret_1:+.2f}%{excess_txt}"

    if bucket == "zhab_breakout":
        if ret_1 <= ZHAB_BO_MISS_RET:
            return "miss", f"T+1 {ret_1:+.2f}% 突破失败{excess_txt}"
        if ret_1 >= 0:
            return "hit", f"T+1 {ret_1:+.2f}% 延续走强{excess_txt}"
        if high_1 is not None and high_1 >= ZHAB_BO_HIT_HIGH_PCT:
            return "hit", f"T+1 盘中冲高 {high_1:+.2f}%，收 {ret_1:+.2f}%{excess_txt}"
        return "neutral", f"T+1 小幅震荡 {ret_1:+.2f}%{excess_txt}"

    if bucket == "zhab_setup":
        broke_sup = bool(p_sup is not None and low_1 is not None and low_1 < p_sup * ZHAB_SETUP_SUP_TOLERANCE)
        if ret_1 <= ZHAB_SETUP_MISS_RET or broke_sup:
            reason = f"破支撑 {p_sup:.2f}" if broke_sup else f"跌破 {ZHAB_SETUP_MISS_RET:+.1f}%"
            return "miss", f"T+1 {ret_1:+.2f}%（{reason}）{excess_txt}"
        if ret_1 >= ZHAB_SETUP_HIT_RET:
            note = f"T+1 {ret_1:+.2f}% 守住支撑{excess_txt}"
            if touched_res:
                note += "，触及上沿"
            return "hit", note
        return "neutral", f"T+1 小幅回撤 {ret_1:+.2f}%{excess_txt}"

    if bucket == "no_chase":
        if ret_1 >= NO_CHASE_MISS_RET:
            return "miss", f"T+1 大涨 {ret_1:+.2f}%（强连板踏空）{excess_txt}"
        if ret_1 <= NO_CHASE_HIT_RET:
            return "hit", f"T+1 {ret_1:+.2f}%，避免追高{excess_txt}"
        if open_1 is not None and close_1 is not None and close_1 < open_1 and ret_1 < NO_CHASE_FADE_CAP:
            return "hit", f"T+1 高开低走，收 {ret_1:+.2f}%{excess_txt}"
        return "neutral", f"T+1 温和波动 {ret_1:+.2f}%{excess_txt}"

    if bucket == "avoid":
        if ret_1 >= AVOID_MISS_RET:
            return "miss", f"T+1 反弹 {ret_1:+.2f}%（回避失误）{excess_txt}"
        if ret_1 <= AVOID_HIT_RET:
            return "hit", f"T+1 {ret_1:+.2f}%，成功规避{excess_txt}"
        return "neutral", f"T+1 小幅波动 {ret_1:+.2f}%{excess_txt}"

    # sideline 只观察，不强判多空
    return "neutral", f"T+1 {ret_1:+.2f}%（仅观察）{excess_txt}"


def _upsert_verify_rows(db: Session, rows: Sequence[Dict[str, Any]]) -> int:
    if not rows:
        return 0
    stmt = text(
        """
        INSERT INTO market_review_plan_verify (
            plan_scope, plan_date, period_key, season, bucket, code, name, stance,
            p_sup, p_res, entry_close,
            eval_date_1, ret_1_pct, high_1_pct, low_1_pct,
            eval_date_3, ret_3_pct,
            eval_date_5, ret_5_pct,
            bench_ret_1_pct, bench_ret_5_pct,
            touched_sup, touched_res,
            outcome, outcome_note, updated_at
        ) VALUES (
            :plan_scope, :plan_date, :period_key, :season, :bucket, :code, :name, :stance,
            :p_sup, :p_res, :entry_close,
            :eval_date_1, :ret_1_pct, :high_1_pct, :low_1_pct,
            :eval_date_3, :ret_3_pct,
            :eval_date_5, :ret_5_pct,
            :bench_ret_1_pct, :bench_ret_5_pct,
            :touched_sup, :touched_res,
            :outcome, :outcome_note, CURRENT_TIMESTAMP
        )
        ON CONFLICT (plan_scope, plan_date, bucket, code) DO UPDATE SET
            period_key      = EXCLUDED.period_key,
            season          = EXCLUDED.season,
            name            = EXCLUDED.name,
            stance          = EXCLUDED.stance,
            p_sup           = EXCLUDED.p_sup,
            p_res           = EXCLUDED.p_res,
            entry_close     = EXCLUDED.entry_close,
            eval_date_1     = EXCLUDED.eval_date_1,
            ret_1_pct       = EXCLUDED.ret_1_pct,
            high_1_pct      = EXCLUDED.high_1_pct,
            low_1_pct       = EXCLUDED.low_1_pct,
            eval_date_3     = EXCLUDED.eval_date_3,
            ret_3_pct       = EXCLUDED.ret_3_pct,
            eval_date_5     = EXCLUDED.eval_date_5,
            ret_5_pct       = EXCLUDED.ret_5_pct,
            bench_ret_1_pct = EXCLUDED.bench_ret_1_pct,
            bench_ret_5_pct = EXCLUDED.bench_ret_5_pct,
            touched_sup     = EXCLUDED.touched_sup,
            touched_res     = EXCLUDED.touched_res,
            outcome         = EXCLUDED.outcome,
            outcome_note    = EXCLUDED.outcome_note,
            updated_at      = CURRENT_TIMESTAMP
        """
    )
    for r in rows:
        db.execute(stmt, r)
    db.commit()
    return len(rows)


def _build_and_save_verify(
    db: Session,
    plan_scope: str,
    plan_date: str,
    picks: Dict[str, Any],
    season: Optional[str] = None,
    period_key: Optional[str] = None,
) -> Dict[str, Any]:
    ensure_verify_table(db)
    d = plan_date[:10]
    items = _extract_plan_items(picks)
    if not items:
        return {"plan_scope": plan_scope, "plan_date": d, "count": 0, "items": []}

    codes = sorted({it["code"] for it in items})
    future_dates = _fetch_future_trading_dates(db, d, limit=5)
    d1 = future_dates[0] if len(future_dates) >= 1 else None
    d3 = future_dates[2] if len(future_dates) >= 3 else None
    d5 = future_dates[4] if len(future_dates) >= 5 else None

    all_dates = [d] + [x for x in (d1, d3, d5) if x]
    quotes = _fetch_quotes_for_dates(db, all_dates, codes)
    bench = _fetch_benchmark_returns(db, d, [x for x in (d1, d5) if x])
    bench_1 = bench.get(d1) if d1 else None
    bench_5 = bench.get(d5) if d5 else None

    records: List[Dict[str, Any]] = []
    for it in items:
        code = it["code"]
        q0 = quotes.get((code, d))
        q1 = quotes.get((code, d1)) if d1 else None
        q3 = quotes.get((code, d3)) if d3 else None
        q5 = quotes.get((code, d5)) if d5 else None

        entry_close = q0.get("close") if q0 else None
        ret_1 = (
            _pct(q1.get("close"), entry_close)
            if (q1 and entry_close is not None)
            else (round(q1["change_percent"], 2) if q1 and q1.get("change_percent") is not None else None)
        )
        high_1 = _pct(q1.get("high"), entry_close) if (q1 and entry_close is not None) else None
        low_1 = _pct(q1.get("low"), entry_close) if (q1 and entry_close is not None) else None
        ret_3 = _pct(q3.get("close"), entry_close) if (q3 and entry_close is not None) else None
        ret_5 = _pct(q5.get("close"), entry_close) if (q5 and entry_close is not None) else None

        p_sup = it["p_sup"]
        p_res = it["p_res"]
        touched_sup = None
        touched_res = None
        if q1:
            if p_sup is not None and q1.get("low") is not None:
                touched_sup = bool(q1["low"] <= p_sup)
            if p_res is not None and q1.get("high") is not None:
                touched_res = bool(q1["high"] >= p_res)

        outcome, note = _judge_outcome(
            it["bucket"], q1, ret_1, high_1, p_sup, p_res, bench_1
        )
        records.append(
            {
                "plan_scope": plan_scope,
                "plan_date": d,
                "period_key": period_key,
                "season": season,
                "bucket": it["bucket"],
                "code": code,
                "name": it["name"],
                "stance": it["stance"],
                "p_sup": p_sup,
                "p_res": p_res,
                "entry_close": entry_close,
                "eval_date_1": d1,
                "ret_1_pct": ret_1,
                "high_1_pct": high_1,
                "low_1_pct": low_1,
                "eval_date_3": d3,
                "ret_3_pct": ret_3,
                "eval_date_5": d5,
                "ret_5_pct": ret_5,
                "bench_ret_1_pct": bench_1,
                "bench_ret_5_pct": bench_5,
                "touched_sup": touched_sup,
                "touched_res": touched_res,
                "outcome": outcome,
                "outcome_note": note[:160],
            }
        )

    saved = _upsert_verify_rows(db, records)
    _delete_stale_verify_rows(db, plan_scope, d, records)
    return {"plan_scope": plan_scope, "plan_date": d, "count": saved, "eval_date_1": d1}


def _delete_stale_verify_rows(
    db: Session,
    plan_scope: str,
    plan_date: str,
    records: Sequence[Dict[str, Any]],
) -> None:
    """去掉本次未再抽出的旧分组行，避免同一股票残留两条验证。"""
    keep = {(str(r.get("bucket") or ""), str(r.get("code") or "")) for r in records}
    rows = db.execute(
        text(
            """
            SELECT bucket, code
            FROM market_review_plan_verify
            WHERE plan_scope = :s AND plan_date = :d
            """
        ),
        {"s": plan_scope, "d": plan_date[:10]},
    ).fetchall()
    stale = [(str(r[0]), str(r[1])) for r in rows if (str(r[0]), str(r[1])) not in keep]
    if not stale:
        return
    for bucket, code in stale:
        db.execute(
            text(
                """
                DELETE FROM market_review_plan_verify
                WHERE plan_scope = :s AND plan_date = :d AND bucket = :b AND code = :c
                """
            ),
            {"s": plan_scope, "d": plan_date[:10], "b": bucket, "c": code},
        )
    db.commit()


def verify_daily_plan(db: Session, plan_date: str) -> Dict[str, Any]:
    """验证指定日期的每日复盘明日个股。"""
    ensure_verify_table(db)
    d = plan_date[:10]
    row = db.execute(
        text(
            """
            SELECT trade_date, season, rules_json
            FROM market_daily_review
            WHERE trade_date = :d
            """
        ),
        {"d": d},
    ).mappings().first()
    if not row:
        return {"plan_scope": "daily", "plan_date": d, "count": 0}
    rules = _as_dict(row.get("rules_json"))
    picks = rules.get("picks") if isinstance(rules.get("picks"), dict) else {}
    return _build_and_save_verify(
        db,
        plan_scope="daily",
        plan_date=d,
        picks=picks,
        season=row.get("season"),
    )


def verify_period_plan(db: Session, kind: str, anchor_date: str) -> Dict[str, Any]:
    """验证指定周/月复盘的下周/下月个股。"""
    from backend_core.market_review.period import get_period_snapshot

    ensure_verify_table(db)
    norm_kind = "month" if str(kind).lower() == "month" else "week"
    snap = get_period_snapshot(db, norm_kind, anchor_date[:10])
    if not snap:
        return {"plan_scope": norm_kind, "plan_date": anchor_date[:10], "count": 0}
    end_date = str(snap.get("end_date") or anchor_date)[:10]
    picks = snap.get("picks") if isinstance(snap.get("picks"), dict) else {}
    return _build_and_save_verify(
        db,
        plan_scope=norm_kind,
        plan_date=end_date,
        picks=picks,
        season=snap.get("end_season"),
        period_key=snap.get("period_key"),
    )


def backfill_recent_plans(db: Session, days: int = 30) -> Dict[str, Any]:
    """回补最近 N 个交易日有快照的每日预案验证。"""
    ensure_verify_table(db)
    rows = db.execute(
        text(
            """
            SELECT trade_date
            FROM market_daily_review
            ORDER BY trade_date DESC
            LIMIT :lim
            """
        ),
        {"lim": max(int(days or 30), 1)},
    ).fetchall()
    dates = [str(r[0])[:10] for r in rows if r and r[0]]
    total_items = 0
    for d in reversed(dates):
        try:
            res = verify_daily_plan(db, d)
            total_items += int(res.get("count") or 0)
        except Exception as exc:
            logger.warning("回补日预案验证失败 plan_date=%s: %s", d, exc)
            db.rollback()
    # 同时回补最近的周/月快照
    period_total = 0
    try:
        prows = db.execute(
            text(
                """
                SELECT period_type, end_date
                FROM market_period_review
                ORDER BY end_date DESC
                LIMIT 20
                """
            )
        ).fetchall()
        for ptype, end_d in prows:
            if not ptype or not end_d:
                continue
            try:
                res = verify_period_plan(db, str(ptype), str(end_d)[:10])
                period_total += int(res.get("count") or 0)
            except Exception as exc:
                logger.warning("回补周期预案验证失败 type=%s end_date=%s: %s", ptype, end_d, exc)
                db.rollback()
    except Exception:
        db.rollback()
    return {
        "days_processed": len(dates),
        "daily_items": total_items,
        "period_items": period_total,
    }


def _avg(vals: Iterable[Optional[float]]) -> Optional[float]:
    nums = [float(v) for v in vals if v is not None]
    if not nums:
        return None
    return round(sum(nums) / len(nums), 2)


def _summarize_rows(rows: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    total = len(rows)
    hits = sum(1 for r in rows if r.get("outcome") == "hit")
    misses = sum(1 for r in rows if r.get("outcome") == "miss")
    neutrals = sum(1 for r in rows if r.get("outcome") == "neutral")
    pendings = sum(1 for r in rows if r.get("outcome") == "pending")
    decided = hits + misses
    hit_rate = round(hits / decided * 100.0, 1) if decided > 0 else None

    def _bucket_stats(bucket: str) -> Dict[str, Any]:
        sub = [r for r in rows if r.get("bucket") == bucket]
        bh = sum(1 for r in sub if r.get("outcome") == "hit")
        bm = sum(1 for r in sub if r.get("outcome") == "miss")
        bd = bh + bm
        ex1 = [
            (r["ret_1_pct"] - r["bench_ret_1_pct"])
            for r in sub
            if r.get("ret_1_pct") is not None and r.get("bench_ret_1_pct") is not None
        ]
        return {
            "bucket": bucket,
            "label": BUCKET_LABELS.get(bucket, bucket),
            "count": len(sub),
            "hits": bh,
            "misses": bm,
            "hit_rate": round(bh / bd * 100.0, 1) if bd > 0 else None,
            "avg_ret_1": _avg(r.get("ret_1_pct") for r in sub),
            "avg_ret_3": _avg(r.get("ret_3_pct") for r in sub),
            "avg_ret_5": _avg(r.get("ret_5_pct") for r in sub),
            "avg_excess_1": _avg(ex1),
        }

    by_bucket = [_bucket_stats(b) for b in BUCKET_ORDER]
    by_bucket = [b for b in by_bucket if b["count"] > 0]

    track_stat = next((b for b in by_bucket if b["bucket"] == "track"), None)
    avoid_rows = [r for r in rows if r.get("bucket") in ("no_chase", "avoid")]
    ah = sum(1 for r in avoid_rows if r.get("outcome") == "hit")
    am = sum(1 for r in avoid_rows if r.get("outcome") == "miss")
    avoid_rate = round(ah / (ah + am) * 100.0, 1) if (ah + am) > 0 else None

    return {
        "total": total,
        "hits": hits,
        "misses": misses,
        "neutrals": neutrals,
        "pendings": pendings,
        "hit_rate": hit_rate,
        "track_avg_ret_1": track_stat["avg_ret_1"] if track_stat else None,
        "track_avg_excess_1": track_stat["avg_excess_1"] if track_stat else None,
        "avoid_rate": avoid_rate,
        "by_bucket": by_bucket,
    }


def _row_to_dict(r: Any) -> Dict[str, Any]:
    d = dict(r)
    if d.get("updated_at") is not None:
        d["updated_at"] = str(d["updated_at"])
    d["bucket_label"] = BUCKET_LABELS.get(d.get("bucket") or "", d.get("bucket") or "")
    if d.get("ret_1_pct") is not None and d.get("bench_ret_1_pct") is not None:
        d["excess_1_pct"] = round(float(d["ret_1_pct"]) - float(d["bench_ret_1_pct"]), 2)
    else:
        d["excess_1_pct"] = None
    return d


def _ensure_backfilled_if_empty(db: Session) -> None:
    try:
        cnt = db.execute(text("SELECT COUNT(*) FROM market_review_plan_verify")).scalar() or 0
        if int(cnt) == 0:
            backfill_recent_plans(db, days=30)
    except Exception as exc:
        logger.warning("自动检查/回补预案验证表失败: %s", exc)
        db.rollback()


def get_daily_verification_for_trade_date(db: Session, trade_date: str) -> Dict[str, Any]:
    """查询上一个有快照的交易日预案在 trade_date 当日的验证结果。"""
    ensure_verify_table(db)
    _ensure_backfilled_if_empty(db)
    td = trade_date[:10]
    prev_row = db.execute(
        text(
            """
            SELECT trade_date, season
            FROM market_daily_review
            WHERE trade_date < :d
            ORDER BY trade_date DESC
            LIMIT 1
            """
        ),
        {"d": td},
    ).mappings().first()
    if not prev_row:
        return {
            "trade_date": td,
            "plan_date": None,
            "season": None,
            "summary": _summarize_rows([]),
            "items": [],
            "note": "未找到上一交易日的复盘快照。",
        }
    plan_date = str(prev_row["trade_date"])[:10]
    rows = db.execute(
        text(
            """
            SELECT *
            FROM market_review_plan_verify
            WHERE plan_scope = 'daily' AND plan_date = :pd
            ORDER BY
                CASE bucket
                    WHEN 'track' THEN 1
                    WHEN 'zhab_breakout' THEN 2
                    WHEN 'zhab_setup' THEN 3
                    WHEN 'no_chase' THEN 4
                    WHEN 'avoid' THEN 5
                    ELSE 6
                END,
                ret_1_pct DESC NULLS LAST,
                code ASC
            """
        ),
        {"pd": plan_date},
    ).mappings().all()

    # 若还没有验证记录，或者原记录都是 pending 而现在可能已有行情，则即时计算一次
    need_calc = not rows or any(r.get("outcome") == "pending" for r in rows)
    if need_calc:
        verify_daily_plan(db, plan_date)
        rows = db.execute(
            text(
                """
                SELECT *
                FROM market_review_plan_verify
                WHERE plan_scope = 'daily' AND plan_date = :pd
                ORDER BY
                    CASE bucket
                        WHEN 'track' THEN 1
                        WHEN 'zhab_breakout' THEN 2
                        WHEN 'zhab_setup' THEN 3
                        WHEN 'no_chase' THEN 4
                        WHEN 'avoid' THEN 5
                        ELSE 6
                    END,
                    ret_1_pct DESC NULLS LAST,
                    code ASC
                """
            ),
            {"pd": plan_date},
        ).mappings().all()

    items = unique_verify_items([_row_to_dict(r) for r in rows])
    return {
        "trade_date": td,
        "plan_date": plan_date,
        "season": prev_row.get("season"),
        "rule_mode": "loose",
        "summary": _summarize_rows(items),
        "items": items,
    }


def get_period_verification_summary(
    db: Session,
    kind: str,
    anchor_date: str,
) -> Dict[str, Any]:
    """汇总周期内所有日预案验证（按分组与情绪季节归因），并附带上一期周期计划验证。"""
    from backend_core.market_review.period import get_period_snapshot

    ensure_verify_table(db)
    _ensure_backfilled_if_empty(db)
    norm_kind = "month" if str(kind).lower() == "month" else "week"
    snap = get_period_snapshot(db, norm_kind, anchor_date[:10])
    if not snap:
        return {
            "kind": norm_kind,
            "period_key": None,
            "start_date": None,
            "end_date": None,
            "summary": _summarize_rows([]),
            "by_season": [],
            "prev_period_plan": None,
            "note": "未找到该区间复盘快照。",
        }

    start_date = str(snap.get("start_date") or "")[:10]
    end_date = str(snap.get("end_date") or "")[:10]
    period_key = snap.get("period_key")

    rows = db.execute(
        text(
            """
            SELECT *
            FROM market_review_plan_verify
            WHERE plan_scope = 'daily'
              AND plan_date >= :s
              AND plan_date <= :e
            ORDER BY plan_date ASC, bucket ASC, code ASC
            """
        ),
        {"s": start_date, "e": end_date},
    ).mappings().all()
    items = unique_verify_items([_row_to_dict(r) for r in rows], key_plan_date=True)
    summary = _summarize_rows(items)

    # 按情绪季节归因（重点看 track，若无 track 则统计全部）
    season_map: Dict[str, List[Dict[str, Any]]] = {}
    for r in items:
        s_key = str(r.get("season") or "未知")
        season_map.setdefault(s_key, []).append(r)

    by_season: List[Dict[str, Any]] = []
    for s_key, s_rows in season_map.items():
        track_sub = [r for r in s_rows if r.get("bucket") == "track"]
        target = track_sub if track_sub else s_rows
        sh = sum(1 for r in target if r.get("outcome") == "hit")
        sm = sum(1 for r in target if r.get("outcome") == "miss")
        sd = sh + sm
        by_season.append(
            {
                "season": s_key,
                "scope": "track" if track_sub else "all",
                "count": len(target),
                "hits": sh,
                "misses": sm,
                "hit_rate": round(sh / sd * 100.0, 1) if sd > 0 else None,
                "avg_ret_1": _avg(r.get("ret_1_pct") for r in target),
                "avg_ret_5": _avg(r.get("ret_5_pct") for r in target),
            }
        )
    by_season.sort(key=lambda x: -x["count"])

    # 上一期周/月计划验证
    prev_period_plan = None
    prev_row = db.execute(
        text(
            """
            SELECT period_key, end_date
            FROM market_period_review
            WHERE period_type = :t AND end_date < :s
            ORDER BY end_date DESC
            LIMIT 1
            """
        ),
        {"t": norm_kind, "s": start_date},
    ).mappings().first()
    if prev_row and prev_row.get("end_date"):
        prev_end = str(prev_row["end_date"])[:10]
        p_rows = db.execute(
            text(
                """
                SELECT *
                FROM market_review_plan_verify
                WHERE plan_scope = :t AND plan_date = :pd
                ORDER BY bucket ASC, ret_5_pct DESC NULLS LAST, code ASC
                """
            ),
            {"t": norm_kind, "pd": prev_end},
        ).mappings().all()
        if not p_rows:
            verify_period_plan(db, norm_kind, prev_end)
            p_rows = db.execute(
                text(
                    """
                    SELECT *
                    FROM market_review_plan_verify
                    WHERE plan_scope = :t AND plan_date = :pd
                    ORDER BY bucket ASC, ret_5_pct DESC NULLS LAST, code ASC
                    """
                ),
                {"t": norm_kind, "pd": prev_end},
            ).mappings().all()
        p_items = unique_verify_items([_row_to_dict(r) for r in p_rows])
        prev_period_plan = {
            "period_key": prev_row.get("period_key"),
            "plan_date": prev_end,
            "summary": _summarize_rows(p_items),
            "items": p_items,
        }

    return {
        "kind": norm_kind,
        "period_key": period_key,
        "start_date": start_date,
        "end_date": end_date,
        "rule_mode": "loose",
        "summary": summary,
        "by_season": by_season,
        "prev_period_plan": prev_period_plan,
    }
