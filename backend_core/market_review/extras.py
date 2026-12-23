# -*- coding: utf-8 -*-
"""复盘增强模块：封板/晋级率、龙虎榜摘要、个人交易日志与交割汇总。"""

from __future__ import annotations

import json
import logging
from typing import Any, Dict, List, Optional

from sqlalchemy import text
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

_JOURNAL_TABLE_READY = False


def _f(v: Any) -> Optional[float]:
    if v is None or v == "":
        return None
    try:
        x = float(v)
        return None if x != x else x
    except (TypeError, ValueError):
        return None


def _yi(v: Any) -> Optional[float]:
    x = _f(v)
    return round(x / 1e8, 2) if x is not None else None


def _as_list(val: Any) -> List[str]:
    if isinstance(val, list):
        return [str(x) for x in val]
    if isinstance(val, str) and val.strip():
        try:
            parsed = json.loads(val)
            return [str(x) for x in parsed] if isinstance(parsed, list) else []
        except Exception:
            return []
    return []


def ensure_journal_table(db: Session, force: bool = False) -> None:
    """幂等创建 market_review_journal 表。"""
    global _JOURNAL_TABLE_READY
    if _JOURNAL_TABLE_READY and not force:
        return
    db.execute(
        text(
            """
            CREATE TABLE IF NOT EXISTS market_review_journal (
                trade_date      VARCHAR(10) PRIMARY KEY,
                position_pct    DOUBLE PRECISION,
                mood_score      INTEGER,
                discipline_json TEXT,
                error_tags_json TEXT,
                reflection_md   TEXT,
                updated_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
    )
    db.commit()
    _JOURNAL_TABLE_READY = True


def _prev_zt_date(db: Session, trade_date: str) -> Optional[str]:
    row = db.execute(
        text(
            """
            SELECT MAX(trade_date)
            FROM stock_zt_pool_daily
            WHERE trade_date < :d
            """
        ),
        {"d": trade_date[:10]},
    ).scalar()
    return str(row)[:10] if row else None


def get_sentiment_promo_and_lhb(db: Session, trade_date: str) -> Dict[str, Any]:
    """计算封板稳固率、连板晋级率（几进几）及龙虎榜/游资摘要。"""
    d = trade_date[:10]
    promo: Dict[str, Any] = {
        "available": False,
        "trade_date": d,
        "prev_date": None,
        "zt_count": 0,
        "solid_count": 0,
        "broken_once_count": 0,
        "total_breaks": 0,
        "solid_rate": None,
        "tiers": [],
        "overall_promo_rate": None,
    }

    try:
        cur_rows = db.execute(
            text(
                """
                SELECT code, board_count, break_count
                FROM stock_zt_pool_daily
                WHERE trade_date = :d
                """
            ),
            {"d": d},
        ).fetchall()
        if cur_rows:
            zt_count = len(cur_rows)
            solid_count = 0
            broken_once_count = 0
            total_breaks = 0
            cur_map: Dict[str, int] = {}
            for code, bcnt, brk in cur_rows:
                c = str(code or "").strip()
                if c:
                    cur_map[c] = int(bcnt or 1)
                bk = int(brk or 0)
                total_breaks += bk
                if bk == 0:
                    solid_count += 1
                else:
                    broken_once_count += 1

            promo["available"] = True
            promo["zt_count"] = zt_count
            promo["solid_count"] = solid_count
            promo["broken_once_count"] = broken_once_count
            promo["total_breaks"] = total_breaks
            promo["solid_rate"] = round(solid_count / zt_count * 100.0, 1) if zt_count else None

            prev_d = _prev_zt_date(db, d)
            promo["prev_date"] = prev_d
            if prev_d:
                prev_rows = db.execute(
                    text(
                        """
                        SELECT code, board_count
                        FROM stock_zt_pool_daily
                        WHERE trade_date = :pd
                        """
                    ),
                    {"pd": prev_d},
                ).fetchall()
                buckets = {
                    "1进2": [0, 0],
                    "2进3": [0, 0],
                    "3进4+": [0, 0],
                }
                all_base = 0
                all_hit = 0
                for code, bcnt in prev_rows:
                    c = str(code or "").strip()
                    if not c:
                        continue
                    b = int(bcnt or 1)
                    hit = c in cur_map
                    all_base += 1
                    if hit:
                        all_hit += 1
                    if b == 1:
                        key = "1进2"
                    elif b == 2:
                        key = "2进3"
                    else:
                        key = "3进4+"
                    buckets[key][1] += 1
                    if hit:
                        buckets[key][0] += 1
                promo["tiers"] = [
                    {
                        "label": k,
                        "promoted": v[0],
                        "base": v[1],
                        "rate": round(v[0] / v[1] * 100.0, 1) if v[1] > 0 else None,
                    }
                    for k, v in buckets.items()
                ]
                promo["overall_promo_rate"] = (
                    round(all_hit / all_base * 100.0, 1) if all_base > 0 else None
                )
    except Exception as exc:
        logger.warning("计算封板与晋级率失败 trade_date=%s: %s", d, exc)
        db.rollback()

    lhb: Dict[str, Any] = {
        "available": False,
        "trade_date": d,
        "board_type": None,
        "stock_count": 0,
        "org_net_yi": None,
        "hot_money_net_yi": None,
        "top_buy": [],
        "top_sell": [],
        "top_seats": [],
    }
    try:
        bt_row = db.execute(
            text(
                """
                SELECT board_type
                FROM dragon_tiger_stock
                WHERE trade_date = :d
                ORDER BY CASE WHEN board_type = 'all' THEN 0 ELSE 1 END
                LIMIT 1
                """
            ),
            {"d": d},
        ).scalar()
        if bt_row:
            bt = str(bt_row)
            s_rows = db.execute(
                text(
                    """
                    SELECT code, name, change_percent, net_value, org_net_value,
                           hot_money_net_value, reason
                    FROM dragon_tiger_stock
                    WHERE trade_date = :d AND board_type = :bt
                    """
                ),
                {"d": d, "bt": bt},
            ).mappings().all()
            if s_rows:
                lhb["available"] = True
                lhb["board_type"] = bt
                lhb["stock_count"] = len(s_rows)
                org_vals = [_f(r.get("org_net_value")) for r in s_rows if r.get("org_net_value") is not None]
                hm_vals = [_f(r.get("hot_money_net_value")) for r in s_rows if r.get("hot_money_net_value") is not None]
                lhb["org_net_yi"] = round(sum(org_vals) / 1e8, 2) if org_vals else None
                lhb["hot_money_net_yi"] = round(sum(hm_vals) / 1e8, 2) if hm_vals else None

                def _fmt_stock(r: Any) -> Dict[str, Any]:
                    return {
                        "code": r.get("code"),
                        "name": r.get("name"),
                        "change_percent": _f(r.get("change_percent")),
                        "net_yi": _yi(r.get("net_value")),
                        "org_net_yi": _yi(r.get("org_net_value")),
                        "hot_money_net_yi": _yi(r.get("hot_money_net_value")),
                        "reason": r.get("reason") or "",
                    }

                sorted_rows = sorted(
                    s_rows,
                    key=lambda r: _f(r.get("net_value")) if _f(r.get("net_value")) is not None else -1e18,
                    reverse=True,
                )
                lhb["top_buy"] = [_fmt_stock(r) for r in sorted_rows[:6]]
                lhb["top_sell"] = [_fmt_stock(r) for r in sorted(sorted_rows, key=lambda r: _f(r.get("net_value")) if _f(r.get("net_value")) is not None else 1e18)[:4]]

            seat_rows = db.execute(
                text(
                    """
                    SELECT seat_name, buy_value, sell_value, net_value
                    FROM dragon_tiger_hot_money
                    WHERE trade_date = :d AND board_type = :bt
                    ORDER BY net_value DESC NULLS LAST
                    LIMIT 6
                    """
                ),
                {"d": d, "bt": bt},
            ).mappings().all()
            lhb["top_seats"] = [
                {
                    "seat_name": r.get("seat_name"),
                    "buy_yi": _yi(r.get("buy_value")),
                    "sell_yi": _yi(r.get("sell_value")),
                    "net_yi": _yi(r.get("net_value")),
                }
                for r in seat_rows
            ]
    except Exception as exc:
        logger.warning("读取龙虎榜摘要失败 trade_date=%s: %s", d, exc)
        db.rollback()

    return {"promo": promo, "lhb": lhb}


def get_journal(db: Session, trade_date: str) -> Dict[str, Any]:
    """获取当日个人复盘日志 + 当日及近期 formal_trades 交割汇总。"""
    ensure_journal_table(db)
    d = trade_date[:10]
    row = db.execute(
        text("SELECT * FROM market_review_journal WHERE trade_date = :d"),
        {"d": d},
    ).mappings().first()

    journal = {
        "trade_date": d,
        "position_pct": _f(row.get("position_pct")) if row else None,
        "mood_score": int(row["mood_score"]) if (row and row.get("mood_score") is not None) else None,
        "discipline": _as_list(row.get("discipline_json")) if row else [],
        "error_tags": _as_list(row.get("error_tags_json")) if row else [],
        "reflection_md": (row.get("reflection_md") or "") if row else "",
        "updated_at": str(row["updated_at"]) if (row and row.get("updated_at")) else None,
    }

    trades_today: List[Dict[str, Any]] = []
    stats_recent: Dict[str, Any] = {
        "closed_count": 0,
        "win_count": 0,
        "win_rate": None,
        "total_pnl": None,
        "avg_pnl_pct": None,
    }
    try:
        t_rows = db.execute(
            text(
                """
                SELECT code, name, source, status, entry_price, exit_price,
                       position_lots, pnl_amount, pnl_percent, entry_at, exit_at
                FROM formal_trades
                WHERE (entry_at IS NOT NULL AND TO_CHAR(entry_at, 'YYYY-MM-DD') = :d)
                   OR (exit_at IS NOT NULL AND TO_CHAR(exit_at, 'YYYY-MM-DD') = :d)
                   OR signal_date = :d
                ORDER BY updated_at DESC
                LIMIT 30
                """
            ),
            {"d": d},
        ).mappings().all()
        for r in t_rows:
            trades_today.append(
                {
                    "code": r.get("code"),
                    "name": r.get("name"),
                    "source": r.get("source"),
                    "status": r.get("status"),
                    "entry_price": _f(r.get("entry_price")),
                    "exit_price": _f(r.get("exit_price")),
                    "position_lots": _f(r.get("position_lots")),
                    "pnl_amount": _f(r.get("pnl_amount")),
                    "pnl_percent": _f(r.get("pnl_percent")),
                    "entry_at": str(r["entry_at"])[:16] if r.get("entry_at") else None,
                    "exit_at": str(r["exit_at"])[:16] if r.get("exit_at") else None,
                }
            )

        c_rows = db.execute(
            text(
                """
                SELECT pnl_amount, pnl_percent
                FROM formal_trades
                WHERE exit_at IS NOT NULL AND pnl_amount IS NOT NULL
                ORDER BY exit_at DESC
                LIMIT 50
                """
            )
        ).fetchall()
        if c_rows:
            closed_count = len(c_rows)
            pnls = [_f(r[0]) for r in c_rows if _f(r[0]) is not None]
            pcts = [_f(r[1]) for r in c_rows if _f(r[1]) is not None]
            wins = sum(1 for x in pnls if x > 0)
            stats_recent = {
                "closed_count": closed_count,
                "win_count": wins,
                "win_rate": round(wins / closed_count * 100.0, 1) if closed_count else None,
                "total_pnl": round(sum(pnls), 2) if pnls else None,
                "avg_pnl_pct": round(sum(pcts) / len(pcts), 2) if pcts else None,
            }
    except Exception as exc:
        logger.warning("读取 formal_trades 交割汇总失败 trade_date=%s: %s", d, exc)
        db.rollback()

    return {
        "journal": journal,
        "trades_today": trades_today,
        "stats_recent": stats_recent,
    }


def save_journal(
    db: Session,
    trade_date: str,
    position_pct: Optional[float] = None,
    mood_score: Optional[int] = None,
    discipline: Optional[List[str]] = None,
    error_tags: Optional[List[str]] = None,
    reflection_md: Optional[str] = None,
) -> Dict[str, Any]:
    """保存当日个人复盘日志（幂等）。"""
    ensure_journal_table(db)
    d = trade_date[:10]
    db.execute(
        text(
            """
            INSERT INTO market_review_journal (
                trade_date, position_pct, mood_score,
                discipline_json, error_tags_json, reflection_md, updated_at
            ) VALUES (
                :d, :position_pct, :mood_score,
                :discipline_json, :error_tags_json, :reflection_md, CURRENT_TIMESTAMP
            )
            ON CONFLICT (trade_date) DO UPDATE SET
                position_pct    = EXCLUDED.position_pct,
                mood_score      = EXCLUDED.mood_score,
                discipline_json = EXCLUDED.discipline_json,
                error_tags_json = EXCLUDED.error_tags_json,
                reflection_md   = EXCLUDED.reflection_md,
                updated_at      = CURRENT_TIMESTAMP
            """
        ),
        {
            "d": d,
            "position_pct": _f(position_pct),
            "mood_score": int(mood_score) if mood_score is not None else None,
            "discipline_json": json.dumps(discipline or [], ensure_ascii=False),
            "error_tags_json": json.dumps(error_tags or [], ensure_ascii=False),
            "reflection_md": reflection_md or "",
        },
    )
    db.commit()
    return get_journal(db, d)
