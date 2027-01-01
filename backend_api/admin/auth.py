"""
管理员认证相关的路由
"""

import logging
from datetime import timedelta
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, status, Form, Request
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy.orm import Session
from datetime import datetime
from pydantic import BaseModel
from backend_api.models import AdminInDB, Admin
from backend_api.database import get_db
from jose import JWTError, jwt

from backend_api.auth import (
    authenticate_admin,
    create_access_token,
    get_current_admin,
    ACCESS_TOKEN_EXPIRE_MINUTES,
    oauth2_scheme,
    revoke_token_jti,
    SECRET_KEY,
    ALGORITHM,
)
from backend_api.services.login_log_service import record_login_log

logger = logging.getLogger(__name__)

class LoginRequest(BaseModel):
    username: str
    password: str


class AdminLoginResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: AdminInDB

# 修改路由前缀以匹配前端请求路径
router = APIRouter(prefix="/api/admin/auth", tags=["admin-auth"])

@router.post("/login", response_model=AdminLoginResponse)
async def login_for_access_token(
    request: Request,
    username: str = Form(...),
    password: str = Form(...),
    db: Session = Depends(get_db)
):
    """管理员登录"""
    client_host = request.client.host if request.client else "unknown"
    user_agent = request.headers.get("user-agent", "unknown")

    admin = authenticate_admin(db, username, password)
    if not admin:
        record_login_log(
            channel="admin",
            username=username,
            success=False,
            failure_reason="用户名或密码错误",
            ip=client_host,
            user_agent=user_agent,
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="用户名或密码错误",
            headers={"WWW-Authenticate": "Bearer"},
        )
    
    # 更新最后登录时间
    try:
        admin.last_login = datetime.now()
        db.commit()
    except Exception as e:
        logger.error(f"更新管理员最后登录时间失败: {e}")
        # 不影响登录流程，继续执行
    
    # 创建访问令牌
    access_token_expires = timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    access_token = create_access_token(
        data={"sub": admin.username, "is_admin": True},
        expires_delta=access_token_expires
    )

    record_login_log(
        channel="admin",
        username=admin.username,
        success=True,
        user_id=admin.id,
        ip=client_host,
        user_agent=user_agent,
    )
    
    return {
        "access_token": access_token,
        "token_type": "bearer",
        "user": AdminInDB.model_validate(admin),
    }

@router.get("/verify")
async def verify_token(
    current_admin: Admin = Depends(get_current_admin)
):
    """验证管理员token"""
    return {
        "valid": True,
        "admin": AdminInDB.from_orm(current_admin)
    }

@router.get("/me", response_model=AdminInDB)
async def read_admin_me(current_admin: Admin = Depends(get_current_admin)):
    """获取当前管理员信息"""
    return current_admin

@router.post("/logout")
async def logout(
    current_admin: Admin = Depends(get_current_admin),
    token: str = Depends(oauth2_scheme),
):
    """管理员登出：吊销当前 Bearer 的 jti"""
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        revoke_token_jti(payload.get("jti"), expires_at=payload.get("exp"))
    except JWTError:
        pass
    return {"message": "登出成功"} 