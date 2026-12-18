# -*- coding: utf-8 -*-
"""SMC 独立策略回测任务与逐笔明细持久化层（smc_backtest_tasks / smc_backtest_trades）。"""

from __future__ import annotations

import csv
import io
import uuid
from datetime import date, datetime
from typing import Any, Dict, List, Optional, Sequence

from sqlalchemy.orm import Session

from .config import (
    exit_reason_label_zh,
    retest_pattern_label_zh,
    signal_type_label_zh,
)
from .json_safe import sanitize_for_pg_json

# Excel 打开 CSV 时强制文本，避免代码列丢前导零（与 CSB 导出一致）
_EXCEL_TEXT_PREFIX = "\u2060"


def _as_date(v: Any) -> Optional[date]:
    if v is None:
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    s = str(v).strip()[:10]
    if not s:
        return None
    try:
        return date.fromisoformat(s)
    except ValueError:
        return None


def _format_code_for_excel(value: Any) -> str:
    raw = str(value or "").replace(_EXCEL_TEXT_PREFIX, "").strip()
    if not raw:
        return ""
    if raw.isdigit() and len(raw) <= 6:
        raw = raw.zfill(6)
    return f"{_EXCEL_TEXT_PREFIX}{raw}"


def export_trades_csv_bytes(trades: Sequence[Dict[str, Any]]) -> bytes:
    buf = io.StringIO()
    buf.write("\ufeff")
    headers = [
        "信号日",
        "代码",
        "名称",
        "买点类型",
        "评分",
        "SMC等级",
        "扫单共振",
        "二次诱盘IDM",
        "回踩形态",
        "入场日",
        "入场价",
        "出场日",
        "出场价",
        "出场原因",
        "收益率%",
        "最大浮盈%",
        "最大回撤%",
        "持仓天数",
        "是否盈利",
    ]
    w = csv.writer(buf)
    w.writerow(headers)
    for t in trades:
        det = t.get("detail") if isinstance(t.get("detail"), dict) else {}
        w.writerow(
            [
                t.get("signal_date") or "",
                _format_code_for_excel(t.get("code")),
                t.get("name") or "",
                signal_type_label_zh(t.get("signal_type")),
                t.get("score") if t.get("score") is not None else "",
                t.get("trade_grade") or "",
                "是" if det.get("sweep_resonance") else "否",
                "是" if det.get("idm_detected") else "否",
                retest_pattern_label_zh(det.get("retest_pattern")),
                t.get("entry_date") or "",
                t.get("entry_price") if t.get("entry_price") is not None else "",
                t.get("exit_date") or "",
                t.get("exit_price") if t.get("exit_price") is not None else "",
                exit_reason_label_zh(t.get("exit_reason")),
                t.get("return_pct") if t.get("return_pct") is not None else "",
                t.get("max_up_pct") if t.get("max_up_pct") is not None else "",
                t.get("max_drawdown_pct") if t.get("max_drawdown_pct") is not None else "",
                t.get("hold_days") if t.get("hold_days") is not None else "",
                "是" if t.get("is_win") else "否",
            ]
        )
    return buf.getvalue().encode("utf-8-sig")


class SMCBacktestStorage:
    """回测任务与逐笔交易明细存储管理。"""

    def create_task(
        self,
        db: Session,
        *,
        name: str,
        config: Dict[str, Any],
        task_id: Optional[str] = None,
    ) -> str:
        from backend_api.models import SMCBacktestTask

        tid = task_id or uuid.uuid4().hex[:16]
        now = datetime.now()
        row = SMCBacktestTask(
            task_id=tid,
            name=str(name or f"SMC回测_{tid}")[:500],
            status="pending",
            progress=0,
            message="任务已创建，等待执行",
            config=sanitize_for_pg_json(config),
            logs=[f"[{now.strftime('%H:%M:%S')}] 任务创建"],
            summary=None,
            error=None,
            created_at=now,
        )
        db.add(row)
        db.commit()
        return tid

    def update_task(
        self,
        db: Session,
        task_id: str,
        *,
        status: Optional[str] = None,
        progress: Optional[int] = None,
        message: Optional[str] = None,
        summary: Optional[Dict[str, Any]] = None,
        error: Optional[str] = None,
        details_csv_bytes: Optional[bytes] = None,
        log_line: Optional[str] = None,
        started_at: Optional[datetime] = None,
        completed_at: Optional[datetime] = None,
    ) -> Optional[Any]:
        from backend_api.models import SMCBacktestTask

        row = db.query(SMCBacktestTask).filter(SMCBacktestTask.task_id == task_id).first()
        if row is None:
            return None
        if status is not None:
            row.status = status
        if progress is not None:
            row.progress = max(0, min(100, int(progress)))
        if message is not None:
            row.message = message
        if summary is not None:
            row.summary = sanitize_for_pg_json(summary)
        if error is not None:
            row.error = error
        if details_csv_bytes is not None:
            row.details_csv_bytes = details_csv_bytes
        if started_at is not None:
            row.started_at = started_at
        if completed_at is not None:
            row.completed_at = completed_at
        if log_line:
            logs = list(row.logs) if isinstance(row.logs, list) else []
            logs.append(f"[{datetime.now().strftime('%H:%M:%S')}] {log_line}")
            row.logs = logs[-200:]
        db.commit()
        return row

    def save_trades(self, db: Session, task_id: str, trades: Sequence[Dict[str, Any]]) -> int:
        from backend_api.models import SMCBacktestTrade

        db.query(SMCBacktestTrade).filter(SMCBacktestTrade.task_id == task_id).delete(
            synchronize_session=False
        )
        now = datetime.now()
        objs: List[Any] = []
        for t in trades:
            sd = _as_date(t.get("signal_date"))
            if sd is None:
                continue
            objs.append(
                SMCBacktestTrade(
                    task_id=task_id,
                    code=str(t.get("code") or ""),
                    name=t.get("name") or "",
                    signal_date=sd,
                    signal_type=str(t.get("signal_type") or ""),
                    score=t.get("score"),
                    trade_grade=t.get("trade_grade"),
                    entry_date=_as_date(t.get("entry_date")),
                    entry_price=t.get("entry_price"),
                    exit_date=_as_date(t.get("exit_date")),
                    exit_price=t.get("exit_price"),
                    exit_reason=t.get("exit_reason"),
                    return_pct=t.get("return_pct"),
                    max_up_pct=t.get("max_up_pct"),
                    max_drawdown_pct=t.get("max_drawdown_pct"),
                    hold_days=t.get("hold_days"),
                    is_win=bool(t.get("is_win")) if t.get("is_win") is not None else None,
                    detail=sanitize_for_pg_json(t.get("detail") or {}),
                    created_at=now,
                )
            )
        if objs:
            db.bulk_save_objects(objs)
        db.commit()
        return len(objs)

    def task_to_dict(self, row: Any, *, include_logs: bool = False) -> Dict[str, Any]:
        out: Dict[str, Any] = {
            "task_id": row.task_id,
            "name": row.name,
            "status": row.status,
            "progress": int(row.progress or 0),
            "message": row.message,
            "config": row.config if isinstance(row.config, dict) else {},
            "summary": row.summary if isinstance(row.summary, dict) else None,
            "error": row.error,
            "has_csv": bool(row.details_csv_bytes),
            "created_at": row.created_at.isoformat(timespec="seconds") if row.created_at else None,
            "started_at": row.started_at.isoformat(timespec="seconds") if row.started_at else None,
            "completed_at": row.completed_at.isoformat(timespec="seconds") if row.completed_at else None,
        }
        if include_logs:
            out["logs"] = row.logs if isinstance(row.logs, list) else []
        return out

    def get_task(self, db: Session, task_id: str, *, include_logs: bool = True) -> Optional[Dict[str, Any]]:
        from backend_api.models import SMCBacktestTask

        row = db.query(SMCBacktestTask).filter(SMCBacktestTask.task_id == task_id).first()
        return self.task_to_dict(row, include_logs=include_logs) if row else None

    def get_csv_bytes(self, db: Session, task_id: str) -> Optional[bytes]:
        """优先按成交明细现算 CSV（中文标签+代码文本列）；无明细时回退任务内固化字节。"""
        from backend_api.models import SMCBacktestTask, SMCBacktestTrade

        rows = (
            db.query(SMCBacktestTrade)
            .filter(SMCBacktestTrade.task_id == task_id)
            .order_by(SMCBacktestTrade.signal_date.desc(), SMCBacktestTrade.score.desc())
            .all()
        )
        if rows:
            items = [
                {
                    "code": r.code,
                    "name": r.name or "",
                    "signal_date": r.signal_date.isoformat() if r.signal_date else None,
                    "signal_type": r.signal_type,
                    "score": r.score,
                    "trade_grade": r.trade_grade,
                    "entry_date": r.entry_date.isoformat() if r.entry_date else None,
                    "entry_price": r.entry_price,
                    "exit_date": r.exit_date.isoformat() if r.exit_date else None,
                    "exit_price": r.exit_price,
                    "exit_reason": r.exit_reason,
                    "return_pct": r.return_pct,
                    "max_up_pct": r.max_up_pct,
                    "max_drawdown_pct": r.max_drawdown_pct,
                    "hold_days": r.hold_days,
                    "is_win": r.is_win,
                    "detail": r.detail if isinstance(r.detail, dict) else {},
                }
                for r in rows
            ]
            return export_trades_csv_bytes(items)

        row = db.query(SMCBacktestTask).filter(SMCBacktestTask.task_id == task_id).first()
        return bytes(row.details_csv_bytes) if (row and row.details_csv_bytes) else None

    def list_tasks(
        self,
        db: Session,
        *,
        status: Optional[str] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Dict[str, Any]:
        from backend_api.models import SMCBacktestTask

        q = db.query(SMCBacktestTask)
        if status:
            q = q.filter(SMCBacktestTask.status == str(status).strip().lower())
        total = q.count()
        rows = (
            q.order_by(SMCBacktestTask.created_at.desc())
            .offset(max(0, int(offset)))
            .limit(max(1, min(200, int(limit))))
            .all()
        )
        return {
            "total": total,
            "items": [self.task_to_dict(r, include_logs=False) for r in rows],
        }

    def list_trades(
        self,
        db: Session,
        task_id: str,
        *,
        limit: int = 200,
        offset: int = 0,
    ) -> Dict[str, Any]:
        from backend_api.models import SMCBacktestTrade

        q = db.query(SMCBacktestTrade).filter(SMCBacktestTrade.task_id == task_id)
        total = q.count()
        rows = (
            q.order_by(SMCBacktestTrade.signal_date.desc(), SMCBacktestTrade.score.desc())
            .offset(max(0, int(offset)))
            .limit(max(1, min(1000, int(limit))))
            .all()
        )
        items = [
            {
                "id": int(r.id),
                "code": r.code,
                "name": r.name or "",
                "signal_date": r.signal_date.isoformat() if r.signal_date else None,
                "signal_type": r.signal_type,
                "score": r.score,
                "trade_grade": r.trade_grade,
                "entry_date": r.entry_date.isoformat() if r.entry_date else None,
                "entry_price": r.entry_price,
                "exit_date": r.exit_date.isoformat() if r.exit_date else None,
                "exit_price": r.exit_price,
                "exit_reason": r.exit_reason,
                "return_pct": r.return_pct,
                "max_up_pct": r.max_up_pct,
                "max_drawdown_pct": r.max_drawdown_pct,
                "hold_days": r.hold_days,
                "is_win": r.is_win,
                "detail": r.detail if isinstance(r.detail, dict) else {},
            }
            for r in rows
        ]
        return {"total": total, "items": items}

    def delete_task(self, db: Session, task_id: str) -> bool:
        from backend_api.models import SMCBacktestTask

        row = db.query(SMCBacktestTask).filter(SMCBacktestTask.task_id == task_id).first()
        if row is None:
            return False
        db.delete(row)
        db.commit()
        return True
