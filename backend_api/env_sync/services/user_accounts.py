# -*- coding: utf-8 -*-
"""用户账号、用户权限覆盖、自选分组与自选股 export·import。

对齐键是 username，不依赖两端自增 id。
用户按 username upsert，不删除对端多出的账号。
权限覆盖 / 自选分组 / 自选股按「用户整包」覆盖：仅当本包里该用户的行数与 scope 一致时，才删除对端多出的记录。
分片若把同一用户拆开，scope 对不上，则只新增/更新，避免误删。
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from sqlalchemy.orm import Session

from backend_api.env_sync.bundle import empty_result, json_safe, make_bundle, parse_dt, table_exists
from backend_api.models import (
    FrontendPermission,
    FrontendRole,
    User,
    UserPermission,
    Watchlist,
    WatchlistGroup,
)

logger = logging.getLogger(__name__)

USER_ACCOUNT_TABLES = (
    "users",
    "user_permissions",
    "watchlist_groups",
    "watchlist",
)

_ROW_LISTS = USER_ACCOUNT_TABLES
_SCOPE_OF = {
    "user_permissions": "user_permission_scope",
    "watchlist_groups": "watchlist_group_scope",
    "watchlist": "watchlist_scope",
}


def _username(raw: Any) -> str:
    if not isinstance(raw, dict):
        return ""
    return str(raw.get("username") or "").strip()


def _group_name(value: Any) -> str:
    text = str(value or "").strip()
    return text or "default"


def _all_usernames(db: Session) -> Optional[List[str]]:
    if not table_exists(db, "users"):
        return None
    rows = db.query(User.username).order_by(User.username.asc()).all()
    return [str(name).strip() for (name,) in rows if name and str(name).strip()]


def _build_scope(
    packed: Sequence[Dict[str, Any]],
    all_usernames: Optional[Sequence[str]],
) -> List[Dict[str, Any]]:
    counts: Dict[str, int] = {}
    for row in packed:
        name = _username(row)
        if not name:
            continue
        counts[name] = counts.get(name, 0) + 1
    if all_usernames is not None:
        for name in all_usernames:
            counts.setdefault(name, 0)
    return [{"username": name, "count": counts[name]} for name in sorted(counts)]


def _scope_index(rows: Optional[List[Dict[str, Any]]]) -> Optional[Dict[str, int]]:
    if rows is None:
        return None
    out: Dict[str, int] = {}
    for raw in rows:
        name = _username(raw)
        if not name or "count" not in raw:
            continue
        try:
            out[name] = int(raw.get("count"))
        except (TypeError, ValueError):
            continue
    return out


def _group_rows(rows: Optional[List[Dict[str, Any]]]) -> Dict[str, List[Dict[str, Any]]]:
    grouped: Dict[str, List[Dict[str, Any]]] = {}
    for raw in rows or []:
        name = _username(raw)
        if not name:
            continue
        grouped.setdefault(name, []).append(raw)
    return grouped


def _user_map(db: Session) -> Dict[str, User]:
    return {
        str(u.username): u
        for u in db.query(User).all()
        if u.username
    }


def export_user_accounts(
    db: Session,
    *,
    env_label: str = "local",
    tables: Optional[List[str]] = None,
) -> Dict[str, Any]:
    selected = set(tables) if tables else set(USER_ACCOUNT_TABLES)
    items: Dict[str, Any] = {}
    umap = {
        int(uid): str(name)
        for uid, name in db.query(User.id, User.username).all()
        if uid is not None and name
    } if table_exists(db, "users") else {}
    role_codes: Dict[int, str] = {}
    if table_exists(db, "frontend_roles"):
        role_codes = {
            int(rid): str(code)
            for rid, code in db.query(FrontendRole.id, FrontendRole.code).all()
            if rid is not None and code
        }
    everyone = _all_usernames(db)

    if "users" in selected:
        if not table_exists(db, "users"):
            logger.warning("env_sync export skip missing table: users")
            items["users"] = []
        else:
            packed = []
            rows = db.query(User).order_by(User.username.asc(), User.id.asc()).all()
            for r in rows:
                name = str(r.username or "").strip()
                if not name:
                    continue
                packed.append(
                    {
                        "username": name,
                        "email": json_safe(r.email),
                        "password_hash": json_safe(r.password_hash),
                        "role": json_safe(r.role) or "user",
                        "role_code": role_codes.get(int(r.role_id)) if r.role_id else None,
                        "status": json_safe(r.status) or "active",
                        "wechat_openid": json_safe(r.wechat_openid),
                        "wechat_userid": json_safe(r.wechat_userid),
                        "wechat_type": json_safe(r.wechat_type),
                        "created_at": json_safe(r.created_at),
                        "last_login": json_safe(r.last_login),
                    }
                )
            items["users"] = packed

    if "user_permissions" in selected:
        if (
            not table_exists(db, "user_permissions")
            or not table_exists(db, "users")
            or not table_exists(db, "frontend_permissions")
        ):
            logger.warning("env_sync export skip missing table: user_permissions")
            items["user_permissions"] = []
        else:
            q = (
                db.query(User.username, FrontendPermission.code, UserPermission.granted)
                .join(User, User.id == UserPermission.user_id)
                .join(
                    FrontendPermission,
                    FrontendPermission.id == UserPermission.permission_id,
                )
                .order_by(User.username.asc(), FrontendPermission.code.asc())
            )
            packed = [
                {
                    "username": str(uname).strip(),
                    "permission_code": str(code).strip(),
                    "granted": bool(granted),
                }
                for uname, code, granted in q.all()
                if uname and code
            ]
            items["user_permissions"] = packed
            items["user_permission_scope"] = _build_scope(packed, everyone)

    if "watchlist_groups" in selected:
        if not table_exists(db, "watchlist_groups") or not table_exists(db, "users"):
            logger.warning("env_sync export skip missing table: watchlist_groups")
            items["watchlist_groups"] = []
        else:
            packed = []
            rows = (
                db.query(WatchlistGroup)
                .order_by(
                    WatchlistGroup.user_id.asc(),
                    WatchlistGroup.group_name.asc(),
                    WatchlistGroup.id.asc(),
                )
                .all()
            )
            for r in rows:
                uname = umap.get(int(r.user_id))
                if not uname:
                    continue
                packed.append(
                    {
                        "username": uname,
                        "group_name": _group_name(r.group_name),
                        "created_at": json_safe(r.created_at),
                    }
                )
            items["watchlist_groups"] = packed
            items["watchlist_group_scope"] = _build_scope(packed, everyone)

    if "watchlist" in selected:
        if not table_exists(db, "watchlist") or not table_exists(db, "users"):
            logger.warning("env_sync export skip missing table: watchlist")
            items["watchlist"] = []
        else:
            packed = []
            rows = (
                db.query(Watchlist)
                .order_by(
                    Watchlist.user_id.asc(),
                    Watchlist.stock_code.asc(),
                    Watchlist.group_name.asc(),
                    Watchlist.id.asc(),
                )
                .all()
            )
            for r in rows:
                uname = umap.get(int(r.user_id))
                code = str(r.stock_code or "").strip()
                if not uname or not code:
                    continue
                packed.append(
                    {
                        "username": uname,
                        "stock_code": code,
                        "stock_name": json_safe(r.stock_name) or code,
                        "group_name": _group_name(r.group_name),
                        "created_at": json_safe(r.created_at),
                    }
                )
            items["watchlist"] = packed
            items["watchlist_scope"] = _build_scope(packed, everyone)

    return make_bundle(module="user_accounts", items=items, env_label=env_label)


def _blank_to_none(value: Any) -> Optional[str]:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _import_users(
    db: Session,
    rows: List[Dict[str, Any]],
    result: Dict[str, Any],
) -> None:
    role_by_code = {
        str(r.code): r
        for r in db.query(FrontendRole).all()
        if r.code
    } if table_exists(db, "frontend_roles") else {}
    by_name = _user_map(db)
    email_owner = {
        str(u.email).strip().lower(): str(u.username)
        for u in by_name.values()
        if u.email
    }

    for raw in rows:
        name = _username(raw)
        if not name:
            result["skipped"] += 1
            result["errors"].append("users: 缺少 username")
            continue
        email = _blank_to_none(raw.get("email"))
        password_hash = _blank_to_none(raw.get("password_hash"))
        if not email or not password_hash:
            result["skipped"] += 1
            result["errors"].append(f"users/{name}: 缺少 email 或 password_hash")
            continue
        owner = email_owner.get(email.lower())
        if owner and owner != name:
            result["skipped"] += 1
            result["errors"].append(f"users/{name}: email 已被用户 {owner} 占用")
            continue
        role_code = _blank_to_none(raw.get("role_code"))
        role_obj = role_by_code.get(role_code) if role_code else None
        if role_code and role_obj is None:
            result["errors"].append(f"users/{name}: 角色不存在 {role_code}")
        existing = by_name.get(name)
        old_email = str(existing.email or "").strip().lower() if existing else ""
        try:
            with db.begin_nested():
                payload = {
                    "email": email,
                    "password_hash": password_hash,
                    "role": _blank_to_none(raw.get("role")) or "user",
                    "status": _blank_to_none(raw.get("status")) or "active",
                    "wechat_openid": _blank_to_none(raw.get("wechat_openid")),
                    "wechat_userid": _blank_to_none(raw.get("wechat_userid")),
                    "wechat_type": _blank_to_none(raw.get("wechat_type")),
                }
                created_at = parse_dt(raw.get("created_at"))
                last_login = parse_dt(raw.get("last_login"))
                if existing:
                    for field, value in payload.items():
                        setattr(existing, field, value)
                    if "created_at" in raw and created_at is not None:
                        existing.created_at = created_at
                    if "last_login" in raw:
                        existing.last_login = last_login
                    if role_obj is not None:
                        existing.role_id = role_obj.id
                    elif not role_code:
                        existing.role_id = None
                    db.flush()
                else:
                    create_kwargs = dict(payload)
                    if created_at is not None:
                        create_kwargs["created_at"] = created_at
                    if "last_login" in raw:
                        create_kwargs["last_login"] = last_login
                    obj = User(
                        username=name,
                        role_id=role_obj.id if role_obj is not None else None,
                        **create_kwargs,
                    )
                    db.add(obj)
                    db.flush()
            if existing:
                if (
                    old_email
                    and old_email != email.lower()
                    and email_owner.get(old_email) == name
                ):
                    email_owner.pop(old_email, None)
                result["updated"] += 1
            else:
                by_name[name] = obj
                result["created"] += 1
            email_owner[email.lower()] = name
        except Exception as e:
            result["errors"].append(f"users/{name}: {e}")
            result["skipped"] += 1


def _note_incomplete(
    result: Dict[str, Any],
    table: str,
    incomplete: List[str],
) -> None:
    if not incomplete:
        return
    shown = "、".join(incomplete[:8])
    more = f" 等 {len(incomplete)} 个" if len(incomplete) > 8 else ""
    result["errors"].append(
        f"{table}: 数据包不完整（{shown}{more}），仅新增/更新，未删除多余记录"
    )


def _import_user_permissions(
    db: Session,
    rows: List[Dict[str, Any]],
    scope_rows: Optional[List[Dict[str, Any]]],
    result: Dict[str, Any],
) -> None:
    scope = _scope_index(scope_rows)
    grouped = _group_rows(rows)
    names: Set[str] = set(grouped)
    if scope is not None:
        names |= set(scope)
    if not names:
        return
    users = _user_map(db)
    perm_by_code = {
        str(p.code): p
        for p in db.query(FrontendPermission).all()
        if p.code
    } if table_exists(db, "frontend_permissions") else {}
    incomplete: List[str] = []

    for name in sorted(names):
        user = users.get(name)
        payload = grouped.get(name) or []
        complete = (
            scope is not None
            and name in scope
            and len(payload) == scope[name]
        )
        if user is None:
            if payload:
                result["skipped"] += len(payload)
                result["errors"].append(f"user_permissions/{name}: 用户不存在，已跳过")
            continue
        desired: Dict[int, bool] = {}
        missing_perm = False
        for raw in payload:
            code = str(raw.get("permission_code") or "").strip()
            if not code or "granted" not in raw:
                result["skipped"] += 1
                result["errors"].append(f"user_permissions/{name}: 缺少 permission_code 或 granted")
                missing_perm = True
                continue
            perm = perm_by_code.get(code)
            if perm is None:
                result["skipped"] += 1
                result["errors"].append(f"user_permissions/{name}: 权限不存在 {code}")
                missing_perm = True
                continue
            desired[int(perm.id)] = bool(raw.get("granted"))
        if missing_perm:
            complete = False
        if scope is not None and name in scope and not complete:
            incomplete.append(name)
        try:
            with db.begin_nested():
                existing = (
                    db.query(UserPermission)
                    .filter(UserPermission.user_id == user.id)
                    .all()
                )
                by_pid = {int(row.permission_id): row for row in existing}
                if complete:
                    for pid, row in list(by_pid.items()):
                        if pid not in desired:
                            db.delete(row)
                            result["updated"] += 1
                for pid, granted in desired.items():
                    row = by_pid.get(pid)
                    if row is not None:
                        row.granted = granted
                        result["updated"] += 1
                    else:
                        db.add(
                            UserPermission(
                                user_id=user.id,
                                permission_id=pid,
                                granted=granted,
                            )
                        )
                        result["created"] += 1
                db.flush()
        except Exception as e:
            result["errors"].append(f"user_permissions/{name}: {e}")
    _note_incomplete(result, "user_permissions", incomplete)


def _import_watchlist_groups(
    db: Session,
    rows: List[Dict[str, Any]],
    scope_rows: Optional[List[Dict[str, Any]]],
    result: Dict[str, Any],
) -> None:
    scope = _scope_index(scope_rows)
    grouped = _group_rows(rows)
    names: Set[str] = set(grouped)
    if scope is not None:
        names |= set(scope)
    if not names:
        return
    users = _user_map(db)
    incomplete: List[str] = []

    for name in sorted(names):
        user = users.get(name)
        payload = grouped.get(name) or []
        valid = [r for r in payload if _group_name(r.get("group_name"))]
        complete = (
            scope is not None
            and name in scope
            and len(payload) == scope[name]
            and len(valid) == len(payload)
        )
        if user is None:
            if payload:
                result["skipped"] += len(payload)
                result["errors"].append(f"watchlist_groups/{name}: 用户不存在，已跳过")
            continue
        if scope is not None and name in scope and not complete:
            incomplete.append(name)
        desired: Dict[str, Dict[str, Any]] = {}
        for raw in valid:
            desired[_group_name(raw.get("group_name"))] = raw
        try:
            with db.begin_nested():
                existing = (
                    db.query(WatchlistGroup)
                    .filter(WatchlistGroup.user_id == user.id)
                    .all()
                )
                by_key: Dict[str, WatchlistGroup] = {}
                for row in existing:
                    key = _group_name(row.group_name)
                    if key in by_key:
                        db.delete(row)
                        result["updated"] += 1
                    else:
                        by_key[key] = row
                if complete:
                    for key, row in list(by_key.items()):
                        if key not in desired:
                            db.delete(row)
                            result["updated"] += 1
                for key, raw in desired.items():
                    created_at = parse_dt(raw.get("created_at"))
                    row = by_key.get(key)
                    if row is not None:
                        if created_at is not None:
                            row.created_at = created_at
                        result["updated"] += 1
                    else:
                        db.add(
                            WatchlistGroup(
                                user_id=user.id,
                                group_name=key,
                                created_at=created_at,
                            )
                        )
                        result["created"] += 1
                db.flush()
        except Exception as e:
            result["errors"].append(f"watchlist_groups/{name}: {e}")
    _note_incomplete(result, "watchlist_groups", incomplete)


def _import_watchlist(
    db: Session,
    rows: List[Dict[str, Any]],
    scope_rows: Optional[List[Dict[str, Any]]],
    result: Dict[str, Any],
) -> None:
    scope = _scope_index(scope_rows)
    grouped = _group_rows(rows)
    names: Set[str] = set(grouped)
    if scope is not None:
        names |= set(scope)
    if not names:
        return
    users = _user_map(db)
    incomplete: List[str] = []

    for name in sorted(names):
        user = users.get(name)
        payload = grouped.get(name) or []
        valid: List[Dict[str, Any]] = []
        for raw in payload:
            code = str(raw.get("stock_code") or "").strip()
            if not code:
                result["skipped"] += 1
                result["errors"].append(f"watchlist/{name}: 缺少 stock_code")
                continue
            valid.append(raw)
        complete = (
            scope is not None
            and name in scope
            and len(payload) == scope[name]
            and len(valid) == len(payload)
        )
        if user is None:
            if payload:
                result["skipped"] += len(payload)
                result["errors"].append(f"watchlist/{name}: 用户不存在，已跳过")
            continue
        if scope is not None and name in scope and not complete:
            incomplete.append(name)
        desired: Dict[Tuple[str, str], Dict[str, Any]] = {}
        for raw in valid:
            code = str(raw.get("stock_code") or "").strip()
            desired[(code, _group_name(raw.get("group_name")))] = raw
        try:
            with db.begin_nested():
                existing = (
                    db.query(Watchlist).filter(Watchlist.user_id == user.id).all()
                )
                by_key: Dict[Tuple[str, str], Watchlist] = {}
                for row in existing:
                    key = (str(row.stock_code or "").strip(), _group_name(row.group_name))
                    if key in by_key:
                        db.delete(row)
                        result["updated"] += 1
                    else:
                        by_key[key] = row
                if complete:
                    for key, row in list(by_key.items()):
                        if key not in desired:
                            db.delete(row)
                            result["updated"] += 1
                for key, raw in desired.items():
                    code, group = key
                    created_at = parse_dt(raw.get("created_at"))
                    stock_name = _blank_to_none(raw.get("stock_name")) or code
                    row = by_key.get(key)
                    if row is not None:
                        row.stock_name = stock_name
                        if created_at is not None:
                            row.created_at = created_at
                        result["updated"] += 1
                    else:
                        db.add(
                            Watchlist(
                                user_id=user.id,
                                stock_code=code,
                                stock_name=stock_name,
                                group_name=group,
                                created_at=created_at,
                            )
                        )
                        result["created"] += 1
                db.flush()
        except Exception as e:
            result["errors"].append(f"watchlist/{name}: {e}")
    _note_incomplete(result, "watchlist", incomplete)


def import_user_accounts(
    db: Session,
    bundle: Dict[str, Any],
    *,
    tables: Optional[List[str]] = None,
) -> Dict[str, Any]:
    result = empty_result()
    items = (bundle or {}).get("items") or {}
    selected = set(tables) if tables else set(USER_ACCOUNT_TABLES)

    # 先账号，再覆盖项与自选，保证新建用户能挂上自选股
    if "users" in selected:
        _import_users(db, items.get("users") or [], result)
    if "user_permissions" in selected:
        scope = items.get("user_permission_scope")
        _import_user_permissions(
            db,
            items.get("user_permissions") or [],
            scope if isinstance(scope, list) else None,
            result,
        )
    if "watchlist_groups" in selected:
        scope = items.get("watchlist_group_scope")
        _import_watchlist_groups(
            db,
            items.get("watchlist_groups") or [],
            scope if isinstance(scope, list) else None,
            result,
        )
    if "watchlist" in selected:
        scope = items.get("watchlist_scope")
        _import_watchlist(
            db,
            items.get("watchlist") or [],
            scope if isinstance(scope, list) else None,
            result,
        )

    db.commit()
    return result


def iter_user_account_chunks(
    bundle: Dict[str, Any],
    *,
    chunk_rows: int = 2000,
) -> List[Dict[str, Any]]:
    """按 username 切包。同一用户的账号、权限、自选必须留在同一片，覆盖删除才安全。"""
    items = dict((bundle or {}).get("items") or {})
    if not items:
        return [bundle]

    limit = max(1, int(chunk_rows))
    order: List[str] = []
    seen: Set[str] = set()
    weight: Dict[str, int] = {}

    def touch(name: str, n: int) -> None:
        if not name:
            return
        if name not in seen:
            seen.add(name)
            order.append(name)
        weight[name] = weight.get(name, 0) + n

    orphans: Dict[str, List[Any]] = {key: [] for key in _ROW_LISTS}
    for key in _ROW_LISTS:
        for raw in items.get(key) or []:
            name = _username(raw)
            if not name:
                orphans[key].append(raw)
                continue
            touch(name, 1)
    for scope_key in _SCOPE_OF.values():
        for raw in items.get(scope_key) or []:
            touch(_username(raw), 0)

    if not order:
        return [bundle]

    groups: List[List[str]] = []
    current: List[str] = []
    current_n = 0
    for name in order:
        n = weight.get(name, 0)
        if current and current_n + max(n, 1) > limit:
            groups.append(current)
            current = []
            current_n = 0
        current.append(name)
        current_n += max(n, 1)
    if current:
        groups.append(current)

    def take(key: str, names: Set[str]) -> List[Any]:
        return [raw for raw in (items.get(key) or []) if _username(raw) in names]

    out: List[Dict[str, Any]] = []
    for index, group in enumerate(groups):
        names = set(group)
        part_items: Dict[str, Any] = {}
        for key in _ROW_LISTS:
            if key not in items:
                continue
            rows = take(key, names)
            if index == 0 and orphans.get(key):
                rows = list(orphans[key]) + rows
            part_items[key] = rows
        for scope_key in _SCOPE_OF.values():
            if scope_key in items:
                part_items[scope_key] = take(scope_key, names)
        if index == 0:
            for key, value in items.items():
                if key not in part_items:
                    part_items[key] = value
        piece = dict(bundle)
        piece["items"] = part_items
        out.append(piece)
    return out or [bundle]
