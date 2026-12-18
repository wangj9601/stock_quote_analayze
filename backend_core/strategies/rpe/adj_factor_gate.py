"""A 股复权因子日更状态与 RPE qfq 预计算门禁。"""

from __future__ import annotations

import json
import logging
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional

from sqlalchemy import text

logger = logging.getLogger(__name__)

_STATUS_PATH = Path(__file__).resolve().parents[2] / "data_collectors" / ".adj_factor_cn_daily_status.json"


def _status_path() -> Path:
    return _STATUS_PATH


def write_adj_factor_daily_status(
    *,
    trade_date: str,
    status: str,
    message: str = "",
    extra: Optional[Dict[str, Any]] = None,
) -> None:
    payload = {
        "job_id": "adj_factor_cn_daily",
        "trade_date": str(trade_date)[:10],
        "status": str(status),
        "message": message or "",
        "updated_at": datetime.now().isoformat(timespec="seconds"),
    }
    if extra:
        payload.update(extra)
    path = _status_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception as e:
        logger.warning("写入 adj_factor_cn_daily 状态失败: %s", e)


def read_adj_factor_daily_status() -> Dict[str, Any]:
    path = _status_path()
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def latest_quote_trade_date(db) -> Optional[str]:
    try:
        row = db.execute(text("SELECT MAX(date) FROM historical_quotes")).fetchone()
        if not row or row[0] is None:
            return None
        d = row[0]
        return d.strftime("%Y-%m-%d") if hasattr(d, "strftime") else str(d)[:10]
    except Exception as e:
        logger.warning("读取最新行情日失败: %s", e)
        try:
            db.rollback()
        except Exception:
            pass
        return None


def latest_adj_factor_date(db) -> Optional[str]:
    try:
        row = db.execute(text("SELECT MAX(trade_date) FROM stock_adj_factor")).fetchone()
        if not row or row[0] is None:
            return None
        d = row[0]
        return d.strftime("%Y-%m-%d") if hasattr(d, "strftime") else str(d)[:10]
    except Exception as e:
        logger.warning("读取 stock_adj_factor 最新日失败: %s", e)
        try:
            db.rollback()
        except Exception:
            pass
        return None


def check_qfq_precompute_gate(db, *, trade_date: str) -> Dict[str, Any]:
    """rpe_v2 / qfq 预计算 fail-closed：前置日更须 completed，且因子覆盖评估日。"""
    date_s = str(trade_date)[:10]
    st = read_adj_factor_daily_status()
    job_ok = (
        str(st.get("status") or "") == "completed"
        and str(st.get("trade_date") or "")[:10] >= date_s
    )
    factor_max = latest_adj_factor_date(db)
    quote_max = latest_quote_trade_date(db)
    coverage_ok = bool(factor_max) and factor_max >= date_s
    ok = bool(job_ok and coverage_ok)
    reason = None
    if not job_ok:
        reason = (
            f"adj_factor_cn_daily 未成功覆盖 {date_s}"
            f"（status={st.get('status')}, job_date={st.get('trade_date')}）"
        )
    elif not coverage_ok:
        reason = (
            f"stock_adj_factor 最新日 {factor_max} 落后于评估日 {date_s}"
            f"（行情最新 {quote_max}）"
        )
    return {
        "ok": ok,
        "reason": reason,
        "job": st,
        "factor_max": factor_max,
        "quote_max": quote_max,
        "trade_date": date_s,
    }


def run_adj_factor_cn_daily(*, trade_date: Optional[str] = None, limit: Optional[int] = None) -> Dict[str, Any]:
    """增量补齐：仅处理评估日有行情、但因子未覆盖该日的 A 股。prefer_db，缺则外网。"""
    from backend_api.database import SessionLocal
    from backend_api.utils.adj_quotes import AdjQuotesError, ensure_adj_factors

    db = SessionLocal()
    try:
        date_s = str(trade_date or latest_quote_trade_date(db) or "")[:10]
        if not date_s:
            write_adj_factor_daily_status(trade_date="", status="failed", message="无交易日")
            return {"ok": False, "error": "无交易日"}
        write_adj_factor_daily_status(trade_date=date_s, status="running", message="running")
        sql = text(
            """
            SELECT DISTINCT hq.code
            FROM historical_quotes hq
            LEFT JOIN (
                SELECT code, MAX(trade_date) AS max_d
                FROM stock_adj_factor
                GROUP BY code
            ) f ON f.code = hq.code
            WHERE hq.date = :d
              AND LENGTH(TRIM(hq.code)) = 6
              AND (f.max_d IS NULL OR f.max_d < :d)
            ORDER BY hq.code
            """
        )
        codes = [str(r[0]).strip() for r in db.execute(sql, {"d": date_s}).fetchall() if r and r[0]]
        if limit is not None and int(limit) > 0:
            codes = codes[: int(limit)]
        ok = skipped = failed = 0
        for code in codes:
            try:
                result = ensure_adj_factors(
                    db,
                    code,
                    force_refresh=False,
                    factor_source="auto",
                    prefer_db=False,
                )
                db.commit()
                if result.get("factor_fetched"):
                    ok += 1
                else:
                    skipped += 1
            except AdjQuotesError as e:
                db.rollback()
                failed += 1
                logger.warning("adj_factor_cn_daily %s 失败: %s", code, getattr(e, "message", e))
            except Exception as e:
                db.rollback()
                failed += 1
                logger.warning("adj_factor_cn_daily %s 异常: %s", code, e)
        factor_max = latest_adj_factor_date(db)
        status = "completed" if failed == 0 else "failed"
        msg = f"codes={len(codes)} fetched={ok} skipped={skipped} failed={failed} factor_max={factor_max}"
        write_adj_factor_daily_status(
            trade_date=date_s,
            status=status,
            message=msg,
            extra={"fetched": ok, "failed": failed, "factor_max": factor_max},
        )
        return {
            "ok": status == "completed",
            "trade_date": date_s,
            "codes": len(codes),
            "fetched": ok,
            "skipped": skipped,
            "failed": failed,
            "factor_max": factor_max,
            "message": msg,
        }
    except Exception as e:
        logger.exception("adj_factor_cn_daily 失败: %s", e)
        write_adj_factor_daily_status(
            trade_date=str(trade_date or "")[:10],
            status="failed",
            message=str(e),
        )
        return {"ok": False, "error": str(e)}
    finally:
        db.close()


def scheduled_adj_factor_cn_daily():
    return run_adj_factor_cn_daily()
