# -*- coding: utf-8 -*-
"""困境反转（Turnaround）独立策略：信号落表与预计算状态存储。

独立表名（不与其他策略共享）：
- `turnaround_signal_trace`：每个交易日每只命中股票的筛选结果快照
- `turnaround_precompute_runs`：每次预计算任务的状态与漏斗统计
"""

from __future__ import annotations

import json
import logging
from datetime import datetime
from typing import Any, Dict, List, Optional, Sequence

from sqlalchemy import bindparam, text
from sqlalchemy.orm import Session

from .config import SIGNAL_STAGE_PRIORITY

logger = logging.getLogger(__name__)

_CREATE_TABLES_SQL = """
CREATE TABLE IF NOT EXISTS turnaround_signal_trace (
    trade_date VARCHAR(10) NOT NULL,
    code VARCHAR(16) NOT NULL,
    name VARCHAR(64),
    industry VARCHAR(64),
    board_segment VARCHAR(16),
    stage VARCHAR(40) NOT NULL,
    stage_label VARCHAR(40),
    total_score DOUBLE PRECISION NOT NULL,
    fundamental_score DOUBLE PRECISION,
    accum_score DOUBLE PRECISION,
    smc_score DOUBLE PRECISION,
    latest_close DOUBLE PRECISION,
    stop_price DOUBLE PRECISION,
    risk_pct DOUBLE PRECISION,
    target_price DOUBLE PRECISION,
    rr_ratio DOUBLE PRECISION,
    drawdown_pct DOUBLE PRECISION,
    box_low DOUBLE PRECISION,
    box_high DOUBLE PRECISION,
    box_amp_pct DOUBLE PRECISION,
    accum_vol_ratio DOUBLE PRECISION,
    detail JSONB,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (trade_date, code)
);
CREATE INDEX IF NOT EXISTS idx_turnaround_trace_date_score
    ON turnaround_signal_trace (trade_date DESC, total_score DESC);
CREATE INDEX IF NOT EXISTS idx_turnaround_trace_stage
    ON turnaround_signal_trace (trade_date DESC, stage);

CREATE TABLE IF NOT EXISTS turnaround_precompute_runs (
    id SERIAL PRIMARY KEY,
    trade_date VARCHAR(10) NOT NULL,
    status VARCHAR(20) NOT NULL,
    boards VARCHAR(64),
    min_score DOUBLE PRECISION,
    universe_count INTEGER DEFAULT 0,
    fundamental_veto INTEGER DEFAULT 0,
    wyckoff_smc_reject INTEGER DEFAULT 0,
    stage_or_score_reject INTEGER DEFAULT 0,
    passed_count INTEGER DEFAULT 0,
    saved_count INTEGER DEFAULT 0,
    duration_sec DOUBLE PRECISION,
    error TEXT,
    funnel_json JSONB,
    started_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    finished_at TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_turnaround_runs_date
    ON turnaround_precompute_runs (trade_date DESC, id DESC);
"""


def ensure_turnaround_tables(db: Session) -> None:
    """幂等创建困境反转独立策略所需的两张表。"""
    db.execute(text(_CREATE_TABLES_SQL))
    db.commit()


def _board_segment(code: str) -> str:
    c = str(code or "").strip().zfill(6)
    if c.startswith(("688", "689")):
        return "KCB"
    if c.startswith(("300", "301")):
        return "CYB"
    if c.startswith("002"):
        return "SZ_SME"
    if c.startswith(("8", "4", "920")):
        return "BJ"
    return "MAIN"


def upsert_turnaround_traces(
    db: Session,
    *,
    trade_date: str,
    results: Sequence[Dict[str, Any]],
    replace_date: bool = True,
) -> int:
    """批量写入指定交易日的困境反转命中结果。"""
    ensure_turnaround_tables(db)
    td = str(trade_date)[:10]
    if replace_date:
        db.execute(text("DELETE FROM turnaround_signal_trace WHERE trade_date = :td"), {"td": td})

    sql = text(
        """
        INSERT INTO turnaround_signal_trace (
            trade_date, code, name, industry, board_segment,
            stage, stage_label, total_score, fundamental_score, accum_score, smc_score,
            latest_close, stop_price, risk_pct, target_price, rr_ratio,
            drawdown_pct, box_low, box_high, box_amp_pct, accum_vol_ratio,
            detail, updated_at
        ) VALUES (
            :trade_date, :code, :name, :industry, :board_segment,
            :stage, :stage_label, :total_score, :fundamental_score, :accum_score, :smc_score,
            :latest_close, :stop_price, :risk_pct, :target_price, :rr_ratio,
            :drawdown_pct, :box_low, :box_high, :box_amp_pct, :accum_vol_ratio,
            CAST(:detail AS JSONB), CURRENT_TIMESTAMP
        )
        ON CONFLICT (trade_date, code) DO UPDATE SET
            name = EXCLUDED.name,
            industry = EXCLUDED.industry,
            board_segment = EXCLUDED.board_segment,
            stage = EXCLUDED.stage,
            stage_label = EXCLUDED.stage_label,
            total_score = EXCLUDED.total_score,
            fundamental_score = EXCLUDED.fundamental_score,
            accum_score = EXCLUDED.accum_score,
            smc_score = EXCLUDED.smc_score,
            latest_close = EXCLUDED.latest_close,
            stop_price = EXCLUDED.stop_price,
            risk_pct = EXCLUDED.risk_pct,
            target_price = EXCLUDED.target_price,
            rr_ratio = EXCLUDED.rr_ratio,
            drawdown_pct = EXCLUDED.drawdown_pct,
            box_low = EXCLUDED.box_low,
            box_high = EXCLUDED.box_high,
            box_amp_pct = EXCLUDED.box_amp_pct,
            accum_vol_ratio = EXCLUDED.accum_vol_ratio,
            detail = EXCLUDED.detail,
            updated_at = CURRENT_TIMESTAMP
        """
    )

    count = 0
    for r in results:
        code = str(r.get("code") or "").strip()
        if not code:
            continue
        metrics = r.get("metrics") or {}
        rp = r.get("risk_plan") or {}
        detail = {
            "reasons": r.get("reasons") or [],
            "risk_notes": r.get("risk_notes") or [],
            "missing_fields": r.get("missing_fields") or [],
            "smc": r.get("smc") or {},
            "fundamental": r.get("fundamental") or {},
            "metrics": metrics,
            "risk_plan": rp,
        }
        db.execute(
            sql,
            {
                "trade_date": td,
                "code": code,
                "name": str(r.get("name") or "")[:64],
                "industry": str(r.get("industry") or "")[:64],
                "board_segment": _board_segment(code),
                "stage": str(r.get("stage") or ""),
                "stage_label": str(r.get("stage_label") or ""),
                "total_score": float(r.get("total_score") or 0.0),
                "fundamental_score": float(r.get("fundamental_score") or 0.0),
                "accum_score": float(r.get("accum_score") or 0.0),
                "smc_score": float(r.get("smc_score") or 0.0),
                "latest_close": metrics.get("latest_close"),
                "stop_price": rp.get("stop_price"),
                "risk_pct": rp.get("risk_pct"),
                "target_price": rp.get("target_price"),
                "rr_ratio": rp.get("rr_ratio"),
                "drawdown_pct": metrics.get("drawdown_pct"),
                "box_low": metrics.get("box_low"),
                "box_high": metrics.get("box_high"),
                "box_amp_pct": metrics.get("box_amp_pct"),
                "accum_vol_ratio": metrics.get("accum_vol_ratio"),
                "detail": json.dumps(detail, ensure_ascii=False, default=str),
            },
        )
        count += 1
    db.commit()
    return count


def query_turnaround_traces(
    db: Session,
    *,
    trade_date: Optional[str] = None,
    stage: Optional[str] = None,
    min_score: float = 0.0,
    board_segments: Optional[Sequence[str]] = None,
    stock_codes: Optional[Sequence[str]] = None,
    limit: int = 200,
) -> Dict[str, Any]:
    """查询已落库的困境反转信号。"""
    ensure_turnaround_tables(db)
    td = str(trade_date)[:10] if trade_date else None
    if not td:
        td = db.execute(text("SELECT MAX(trade_date) FROM turnaround_signal_trace")).scalar()
    if not td:
        return {"trade_date": None, "results": [], "total": 0}

    where = ["trade_date = :td", "total_score >= :min_score"]
    params: Dict[str, Any] = {"td": td, "min_score": float(min_score)}
    expanding: List[Any] = []

    if stage:
        where.append("stage = :stage")
        params["stage"] = str(stage).strip().upper()

    segs = [str(s).strip().upper() for s in (board_segments or []) if str(s).strip() and str(s).strip().upper() != "ALL"]
    if segs:
        where.append("board_segment IN :segs")
        params["segs"] = segs
        expanding.append(bindparam("segs", expanding=True))

    codes = [str(c).strip().zfill(6) if str(c).strip().isdigit() else str(c).strip() for c in (stock_codes or []) if str(c).strip()]
    if codes:
        where.append("code IN :codes")
        params["codes"] = codes
        expanding.append(bindparam("codes", expanding=True))

    sql_text = (
        f"SELECT * FROM turnaround_signal_trace "
        f"WHERE {' AND '.join(where)} "
        f"ORDER BY total_score DESC, smc_score DESC "
        f"LIMIT :lim"
    )
    params["lim"] = max(1, min(int(limit), 1000))
    stmt = text(sql_text)
    if expanding:
        stmt = stmt.bindparams(*expanding)

    rows = db.execute(stmt, params).mappings().all()
    items: List[Dict[str, Any]] = []
    for r in rows:
        det = r["detail"] if isinstance(r["detail"], dict) else {}
        items.append(
            {
                "trade_date": r["trade_date"],
                "code": r["code"],
                "name": r["name"] or "",
                "industry": r["industry"] or "",
                "board_segment": r["board_segment"] or "",
                "stage": r["stage"],
                "stage_label": r["stage_label"] or r["stage"],
                "total_score": r["total_score"],
                "fundamental_score": r["fundamental_score"],
                "accum_score": r["accum_score"],
                "smc_score": r["smc_score"],
                "reasons": det.get("reasons") or [],
                "risk_notes": det.get("risk_notes") or [],
                "missing_fields": det.get("missing_fields") or [],
                "metrics": det.get("metrics") or {
                    "latest_close": r["latest_close"],
                    "drawdown_pct": r["drawdown_pct"],
                    "box_low": r["box_low"],
                    "box_high": r["box_high"],
                    "box_amp_pct": r["box_amp_pct"],
                    "accum_vol_ratio": r["accum_vol_ratio"],
                },
                "risk_plan": det.get("risk_plan") or {
                    "stop_price": r["stop_price"],
                    "risk_pct": r["risk_pct"],
                    "target_price": r["target_price"],
                    "rr_ratio": r["rr_ratio"],
                },
                "smc": det.get("smc") or {},
                "fundamental": det.get("fundamental") or {},
                "_from_cache": True,
            }
        )

    # 与内存筛选排序一致：阶段优先级 DESC -> 总分 DESC -> SMC分 DESC
    items.sort(
        key=lambda x: (
            SIGNAL_STAGE_PRIORITY.get(str(x.get("stage")), 0),
            float(x.get("total_score") or 0.0),
            float(x.get("smc_score") or 0.0),
        ),
        reverse=True,
    )
    return {"trade_date": td, "results": items, "total": len(items)}


def list_available_trade_dates(db: Session, limit: int = 30) -> List[str]:
    ensure_turnaround_tables(db)
    rows = db.execute(
        text(
            "SELECT DISTINCT trade_date FROM turnaround_signal_trace "
            "ORDER BY trade_date DESC LIMIT :lim"
        ),
        {"lim": max(1, int(limit))},
    ).fetchall()
    return [str(r[0]) for r in rows if r[0]]


def create_precompute_run(
    db: Session,
    *,
    trade_date: str,
    boards: str,
    min_score: float,
) -> int:
    ensure_turnaround_tables(db)
    row_id = db.execute(
        text(
            """
            INSERT INTO turnaround_precompute_runs (trade_date, status, boards, min_score, started_at)
            VALUES (:td, 'running', :boards, :min_score, :now)
            RETURNING id
            """
        ),
        {"td": str(trade_date)[:10], "boards": boards, "min_score": float(min_score), "now": datetime.now()},
    ).scalar()
    db.commit()
    return int(row_id)


def finish_precompute_run(
    db: Session,
    *,
    run_id: int,
    status: str,
    funnel: Optional[Dict[str, Any]] = None,
    saved_count: int = 0,
    duration_sec: float = 0.0,
    error: Optional[str] = None,
) -> None:
    f = funnel or {}
    db.execute(
        text(
            """
            UPDATE turnaround_precompute_runs
            SET status = :status,
                universe_count = :universe_count,
                fundamental_veto = :fundamental_veto,
                wyckoff_smc_reject = :wyckoff_smc_reject,
                stage_or_score_reject = :stage_or_score_reject,
                passed_count = :passed_count,
                saved_count = :saved_count,
                duration_sec = :duration_sec,
                error = :error,
                funnel_json = CAST(:funnel_json AS JSONB),
                finished_at = :now
            WHERE id = :id
            """
        ),
        {
            "id": int(run_id),
            "status": status,
            "universe_count": int(f.get("universe") or 0),
            "fundamental_veto": int(f.get("fundamental_veto") or 0),
            "wyckoff_smc_reject": int(f.get("wyckoff_smc_reject") or 0),
            "stage_or_score_reject": int(f.get("stage_or_score_reject") or 0),
            "passed_count": int(f.get("passed") or 0),
            "saved_count": int(saved_count),
            "duration_sec": round(float(duration_sec), 2),
            "error": error,
            "funnel_json": json.dumps(f, ensure_ascii=False, default=str),
            "now": datetime.now(),
        },
    )
    db.commit()


def latest_precompute_run(db: Session) -> Optional[Dict[str, Any]]:
    ensure_turnaround_tables(db)
    row = db.execute(
        text("SELECT * FROM turnaround_precompute_runs ORDER BY id DESC LIMIT 1")
    ).mappings().first()
    if not row:
        return None
    return {
        "id": row["id"],
        "trade_date": row["trade_date"],
        "status": row["status"],
        "boards": row["boards"],
        "min_score": row["min_score"],
        "universe_count": row["universe_count"],
        "fundamental_veto": row["fundamental_veto"],
        "wyckoff_smc_reject": row["wyckoff_smc_reject"],
        "stage_or_score_reject": row["stage_or_score_reject"],
        "passed_count": row["passed_count"],
        "saved_count": row["saved_count"],
        "duration_sec": row["duration_sec"],
        "error": row["error"],
        "funnel": row["funnel_json"] if isinstance(row["funnel_json"], dict) else None,
        "started_at": row["started_at"].isoformat(timespec="seconds") if row["started_at"] else None,
        "finished_at": row["finished_at"].isoformat(timespec="seconds") if row["finished_at"] else None,
    }


def get_risk_snapshot_coverage(db: Session) -> Dict[str, Any]:
    """统计 stock_financial_risk_snapshot 扩展财务字段覆盖率（缺失表安全返回 0）。"""
    try:
        row = db.execute(
            text(
                """
                SELECT COUNT(DISTINCT code) AS stock_count,
                       COUNT(*) AS row_count,
                       MAX(report_date) AS latest_report_date
                FROM stock_financial_risk_snapshot
                """
            )
        ).mappings().first()
        return {
            "table_exists": True,
            "stock_count": int((row or {}).get("stock_count") or 0),
            "row_count": int((row or {}).get("row_count") or 0),
            "latest_report_date": (row or {}).get("latest_report_date"),
        }
    except Exception:
        try:
            db.rollback()
        except Exception:
            pass
        return {
            "table_exists": False,
            "stock_count": 0,
            "row_count": 0,
            "latest_report_date": None,
        }
