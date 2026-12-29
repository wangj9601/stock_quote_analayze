# -*- coding: utf-8 -*-
"""管理端 API：系统自选股查询、强制按股票删除、按记录批量删除。"""

from __future__ import annotations

import logging
import re
from typing import Any, Dict, List, Optional, Sequence, Set

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from backend_api.auth import get_current_admin
from backend_api.database import get_db
from backend_api.models import Admin, User, Watchlist

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/admin/watchlist", tags=["admin-watchlist"])


def _require_admin(admin: Admin = Depends(get_current_admin)) -> Admin:
    return admin


def _normalize_code(raw: str) -> str:
    s = str(raw or "").strip().upper()
    if not s:
        return ""
    if "." in s:
        head, tail = s.rsplit(".", 1)
        if tail in ("SH", "SZ", "BJ", "HK") and head:
            s = head
    if s.startswith(("SH", "SZ", "BJ", "HK")) and len(s) > 2:
        rest = s[2:]
        if rest.isdigit():
            s = rest
    return s


def _expand_code_variants(raw_codes: Sequence[str]) -> Set[str]:
    """展开股票代码的常见前缀/后缀变体，确保强制删除不遗漏历史格式。"""
    variants: Set[str] = set()
    for item in raw_codes:
        raw = str(item or "").strip()
        if not raw:
            continue
        upper = raw.upper()
        variants.add(raw)
        variants.add(upper)
        variants.add(raw.lower())
        norm = _normalize_code(upper)
        if not norm:
            continue
        variants.add(norm)
        if norm.isdigit():
            for pfx in ("SH", "SZ", "BJ", "HK"):
                variants.add(f"{pfx}{norm}")
                variants.add(f"{pfx.lower()}{norm}")
                variants.add(f"{norm}.{pfx}")
                variants.add(f"{norm}.{pfx.lower()}")
    return variants


def _parse_code_list(raw_codes: Sequence[str]) -> List[str]:
    out: List[str] = []
    seen: Set[str] = set()
    for entry in raw_codes:
        parts = re.split(r"[\s,，;；]+", str(entry or "").strip())
        for part in parts:
            c = part.strip()
            if not c:
                continue
            key = c.upper()
            if key not in seen:
                seen.add(key)
                out.append(c)
    return out


class ForceDeleteStocksRequest(BaseModel):
    stock_codes: List[str] = Field(
        ..., min_length=1, description="要强制删除的股票代码列表（支持单只或多只）"
    )
    user_id: Optional[int] = Field(
        None, description="可选：仅删除指定用户的该股票；留空则从系统所有用户中强制删除"
    )


class BatchDeleteRecordsRequest(BaseModel):
    ids: List[int] = Field(..., min_length=1, description="要批量删除的自选股记录 ID 列表")


def _build_summary(db: Session, *, user_id: Optional[int] = None) -> Dict[str, int]:
    q = db.query(
        func.count(Watchlist.id),
        func.count(func.distinct(Watchlist.stock_code)),
        func.count(func.distinct(Watchlist.user_id)),
    )
    if user_id is not None:
        q = q.filter(Watchlist.user_id == int(user_id))
    row = q.first()
    return {
        "total_records": int(row[0] or 0) if row else 0,
        "distinct_stocks": int(row[1] or 0) if row else 0,
        "distinct_users": int(row[2] or 0) if row else 0,
    }


@router.get("/users")
async def list_watchlist_users(
    db: Session = Depends(get_db),
    _admin: Admin = Depends(_require_admin),
) -> Dict[str, Any]:
    rows = (
        db.query(
            User.id.label("user_id"),
            User.username.label("username"),
            func.count(Watchlist.id).label("watchlist_count"),
        )
        .join(Watchlist, Watchlist.user_id == User.id)
        .group_by(User.id, User.username)
        .having(func.count(Watchlist.id) > 0)
        .order_by(func.count(Watchlist.id).desc(), User.id.asc())
        .all()
    )
    items = [
        {
            "user_id": int(r.user_id),
            "username": r.username or f"用户#{r.user_id}",
            "watchlist_count": int(r.watchlist_count or 0),
        }
        for r in rows
    ]
    return {"success": True, "data": {"items": items}}


@router.get("/stocks")
async def list_watchlist_stocks(
    keyword: Optional[str] = Query(None, description="股票代码或名称模糊搜索"),
    user_id: Optional[int] = Query(None, description="按用户 ID 过滤"),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
    _admin: Admin = Depends(_require_admin),
) -> Dict[str, Any]:
    """按股票代码聚合展示系统自选股，方便按股票一键强制删除或批量删除。"""
    q = db.query(
        Watchlist.stock_code,
        Watchlist.stock_name,
        Watchlist.user_id,
        Watchlist.group_name,
        Watchlist.created_at,
        User.username,
    ).outerjoin(User, User.id == Watchlist.user_id)

    if user_id is not None:
        q = q.filter(Watchlist.user_id == int(user_id))
    kw = (keyword or "").strip()
    if kw:
        like_kw = f"%{kw}%"
        q = q.filter(
            or_(
                Watchlist.stock_code.ilike(like_kw),
                Watchlist.stock_name.ilike(like_kw),
            )
        )

    rows = q.all()
    grouped: Dict[str, Dict[str, Any]] = {}
    for code, name, uid, gname, created_at, uname in rows:
        raw_code = str(code or "").strip()
        if not raw_code:
            continue
        key = _normalize_code(raw_code) or raw_code.upper()
        bucket = grouped.get(key)
        if bucket is None:
            bucket = {
                "stock_code": key,
                "raw_codes": set(),
                "stock_name": str(name or "").strip(),
                "record_count": 0,
                "user_ids": set(),
                "usernames": set(),
                "groups": set(),
                "latest_created_at": None,
            }
            grouped[key] = bucket
        bucket["raw_codes"].add(raw_code)
        if not bucket["stock_name"] and name:
            bucket["stock_name"] = str(name).strip()
        bucket["record_count"] += 1
        if uid is not None:
            bucket["user_ids"].add(int(uid))
        if uname:
            bucket["usernames"].add(str(uname))
        elif uid is not None:
            bucket["usernames"].add(f"用户#{uid}")
        if gname:
            bucket["groups"].add(str(gname))
        if created_at is not None:
            ts = created_at.isoformat(timespec="seconds") if hasattr(created_at, "isoformat") else str(created_at)
            if bucket["latest_created_at"] is None or ts > bucket["latest_created_at"]:
                bucket["latest_created_at"] = ts

    all_items = sorted(
        grouped.values(),
        key=lambda x: (-len(x["user_ids"]), -x["record_count"], x["stock_code"]),
    )
    total = len(all_items)
    start = (page - 1) * page_size
    page_items = [
        {
            "stock_code": it["stock_code"],
            "raw_codes": sorted(it["raw_codes"]),
            "stock_name": it["stock_name"],
            "record_count": it["record_count"],
            "user_count": len(it["user_ids"]),
            "usernames": sorted(it["usernames"]),
            "groups": sorted(it["groups"]),
            "latest_created_at": it["latest_created_at"],
        }
        for it in all_items[start : start + page_size]
    ]

    return {
        "success": True,
        "data": {
            "items": page_items,
            "total": total,
            "page": page,
            "page_size": page_size,
            "summary": _build_summary(db, user_id=user_id),
        },
    }


@router.get("/records")
async def list_watchlist_records(
    keyword: Optional[str] = Query(None, description="股票代码或名称模糊搜索"),
    user_id: Optional[int] = Query(None, description="按用户 ID 过滤"),
    group_name: Optional[str] = Query(None, description="按分组名称模糊搜索"),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
    _admin: Admin = Depends(_require_admin),
) -> Dict[str, Any]:
    """按明细记录分页查询用户自选股。"""
    q = db.query(Watchlist, User.username).outerjoin(User, User.id == Watchlist.user_id)
    if user_id is not None:
        q = q.filter(Watchlist.user_id == int(user_id))
    kw = (keyword or "").strip()
    if kw:
        like_kw = f"%{kw}%"
        q = q.filter(
            or_(
                Watchlist.stock_code.ilike(like_kw),
                Watchlist.stock_name.ilike(like_kw),
            )
        )
    grp = (group_name or "").strip()
    if grp:
        q = q.filter(Watchlist.group_name.ilike(f"%{grp}%"))

    total = q.count()
    rows = (
        q.order_by(Watchlist.created_at.desc(), Watchlist.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
        .all()
    )
    items = []
    for wl, uname in rows:
        created_s = (
            wl.created_at.isoformat(timespec="seconds")
            if hasattr(wl.created_at, "isoformat") and wl.created_at is not None
            else (str(wl.created_at) if wl.created_at is not None else None)
        )
        items.append(
            {
                "id": int(wl.id),
                "user_id": int(wl.user_id),
                "username": uname or f"用户#{wl.user_id}",
                "stock_code": str(wl.stock_code or ""),
                "stock_name": str(wl.stock_name or ""),
                "group_name": str(wl.group_name or "default"),
                "created_at": created_s,
            }
        )

    return {
        "success": True,
        "data": {
            "items": items,
            "total": total,
            "page": page,
            "page_size": page_size,
            "summary": _build_summary(db, user_id=user_id),
        },
    }


@router.post("/force-delete-stocks")
async def force_delete_watchlist_stocks(
    body: ForceDeleteStocksRequest,
    db: Session = Depends(get_db),
    admin: Admin = Depends(_require_admin),
) -> Dict[str, Any]:
    """按股票代码强制/批量删除自选股（默认跨全部用户清除）。"""
    codes = _parse_code_list(body.stock_codes)
    if not codes:
        raise HTTPException(400, "请至少提供一个有效的股票代码")

    variants = _expand_code_variants(codes)
    q = db.query(Watchlist).filter(Watchlist.stock_code.in_(list(variants)))
    if body.user_id is not None:
        q = q.filter(Watchlist.user_id == int(body.user_id))

    matched = q.all()
    if not matched:
        return {
            "success": True,
            "data": {
                "deleted_count": 0,
                "affected_users": 0,
                "stock_codes": codes,
                "user_id": body.user_id,
            },
            "message": "未找到匹配的自选股记录",
        }

    affected_users = len({int(r.user_id) for r in matched if r.user_id is not None})
    deleted_ids = [int(r.id) for r in matched]
    deleted_count = (
        db.query(Watchlist)
        .filter(Watchlist.id.in_(deleted_ids))
        .delete(synchronize_session=False)
    )
    db.commit()

    logger.info(
        "管理员 %s 强制删除自选股 codes=%s user_id=%s deleted=%s affected_users=%s",
        getattr(admin, "username", "admin"),
        codes,
        body.user_id,
        deleted_count,
        affected_users,
    )
    return {
        "success": True,
        "data": {
            "deleted_count": int(deleted_count or 0),
            "affected_users": affected_users,
            "stock_codes": codes,
            "user_id": body.user_id,
        },
        "message": f"已强制删除 {deleted_count} 条自选股记录（涉及 {affected_users} 位用户）",
    }


@router.post("/batch-delete-records")
async def batch_delete_watchlist_records(
    body: BatchDeleteRecordsRequest,
    db: Session = Depends(get_db),
    admin: Admin = Depends(_require_admin),
) -> Dict[str, Any]:
    """按自选股记录 ID 批量删除。"""
    clean_ids = sorted({int(x) for x in body.ids if int(x) > 0})
    if not clean_ids:
        raise HTTPException(400, "请选择要删除的自选股记录")

    deleted_count = (
        db.query(Watchlist)
        .filter(Watchlist.id.in_(clean_ids))
        .delete(synchronize_session=False)
    )
    db.commit()

    logger.info(
        "管理员 %s 批量删除自选股记录 ids=%s deleted=%s",
        getattr(admin, "username", "admin"),
        len(clean_ids),
        deleted_count,
    )
    return {
        "success": True,
        "data": {"deleted_count": int(deleted_count or 0)},
        "message": f"已批量删除 {deleted_count} 条自选股记录",
    }


@router.delete("/records/{record_id}")
async def delete_watchlist_record(
    record_id: int,
    db: Session = Depends(get_db),
    admin: Admin = Depends(_require_admin),
) -> Dict[str, Any]:
    """删除单条自选股记录。"""
    row = db.query(Watchlist).filter(Watchlist.id == int(record_id)).first()
    if not row:
        raise HTTPException(404, "自选股记录不存在")
    stock_code = row.stock_code
    user_id = row.user_id
    db.delete(row)
    db.commit()

    logger.info(
        "管理员 %s 删除单条自选股 id=%s code=%s user_id=%s",
        getattr(admin, "username", "admin"),
        record_id,
        stock_code,
        user_id,
    )
    return {
        "success": True,
        "data": {"deleted_id": int(record_id), "stock_code": stock_code, "user_id": user_id},
        "message": "已删除该自选股记录",
    }
