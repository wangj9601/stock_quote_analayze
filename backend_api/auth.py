"""
认证相关的工具函数
"""

from datetime import datetime, timedelta
from typing import Optional, Union, Set
from jose import JWTError, jwt
from passlib.context import CryptContext
from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy import text as sa_text
from sqlalchemy.orm import Session
import hashlib
import logging
import bcrypt
import uuid
from threading import Lock

from backend_api.models import User, Admin, TokenData
from backend_api.database import get_db, SessionLocal
from backend_api.config import JWT_CONFIG

# 配置日志
logger = logging.getLogger(__name__)

# 进程内 JWT 吊销缓存（jti）+ PostgreSQL auth_revoked_tokens 持久化表（支持多 Worker 跨进程同步）
_revoked_jtis: Set[str] = set()
_revoked_lock = Lock()
_last_revoked_cleanup_ts: float = 0.0


def _parse_exp_to_utc(exp_value) -> datetime:
    """将 JWT exp（int/float/datetime）转换为 UTC naive datetime，默认回退当前时间 + ACCESS_TOKEN_EXPIRE_MINUTES。"""
    if isinstance(exp_value, datetime):
        return exp_value.replace(tzinfo=None)
    if isinstance(exp_value, (int, float)):
        try:
            return datetime.utcfromtimestamp(float(exp_value))
        except (ValueError, OSError, OverflowError):
            pass
    return datetime.utcnow() + timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)


def revoke_token_jti(
    jti: Optional[str],
    expires_at: Optional[Union[datetime, int, float]] = None,
    db: Optional[Session] = None,
) -> None:
    """吊销 JWT jti：先写入本进程缓存，再持久化到 PostgreSQL auth_revoked_tokens 以同步所有 Worker。"""
    if not jti:
        return
    with _revoked_lock:
        _revoked_jtis.add(jti)

    exp_dt = _parse_exp_to_utc(expires_at)
    now_utc = datetime.utcnow()
    own_session = db is None
    sess = db if db is not None else SessionLocal()
    try:
        sess.execute(
            sa_text(
                "INSERT INTO auth_revoked_tokens (jti, revoked_at, expires_at) "
                "VALUES (:jti, :now_utc, :exp) "
                "ON CONFLICT (jti) DO NOTHING"
            ),
            {"jti": jti, "now_utc": now_utc, "exp": exp_dt},
        )
        # 每 10 分钟顺带清理一次已过期的吊销记录，避免表膨胀
        global _last_revoked_cleanup_ts
        import time as _time

        now_ts = _time.monotonic()
        if now_ts - _last_revoked_cleanup_ts > 600:
            sess.execute(
                sa_text("DELETE FROM auth_revoked_tokens WHERE expires_at < :now_utc"),
                {"now_utc": now_utc},
            )
            _last_revoked_cleanup_ts = now_ts
        sess.commit()
    except Exception as e:
        logger.warning("写入 auth_revoked_tokens 失败（已回退进程内吊销缓存）: %s", e)
        try:
            sess.rollback()
        except Exception:
            pass
    finally:
        if own_session:
            try:
                sess.close()
            except Exception:
                pass


def is_jti_revoked(jti: Optional[str], db: Optional[Session] = None) -> bool:
    """检查 JWT jti 是否已吊销：先查进程内缓存，未命中再查 PostgreSQL（复用来访 Session，零额外连接）。"""
    if not jti:
        return False
    with _revoked_lock:
        if jti in _revoked_jtis:
            return True

    own_session = db is None
    sess = db if db is not None else SessionLocal()
    try:
        row = sess.execute(
            sa_text(
                "SELECT 1 FROM auth_revoked_tokens "
                "WHERE jti = :jti AND expires_at >= :now_utc LIMIT 1"
            ),
            {"jti": jti, "now_utc": datetime.utcnow()},
        ).first()
        if row is not None:
            with _revoked_lock:
                _revoked_jtis.add(jti)
            return True
        return False
    except Exception as e:
        logger.debug("查询 auth_revoked_tokens 失败（降级仅用进程内缓存）: %s", e)
        try:
            sess.rollback()
        except Exception:
            pass
        return False
    finally:
        if own_session:
            try:
                sess.close()
            except Exception:
                pass

# 密码加密上下文
pwd_context = CryptContext(
    schemes=["bcrypt", "sha256_crypt"],  # 支持 bcrypt 和 sha256_crypt
    deprecated="auto",
    sha256_crypt__default_rounds=50000  # 设置 SHA-256 的迭代次数
)

# OAuth2 scheme
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="api/auth/login")
oauth2_scheme_optional = OAuth2PasswordBearer(tokenUrl="api/auth/login", auto_error=False)

# JWT配置
SECRET_KEY = JWT_CONFIG["secret_key"]
ALGORITHM = JWT_CONFIG["algorithm"]
ACCESS_TOKEN_EXPIRE_MINUTES = JWT_CONFIG["access_token_expire_minutes"]

def verify_password(plain_password: str, hashed_password: str) -> bool:
    """验证密码
    
    bcrypt 限制密码长度不能超过72字节，如果超过则截断
    """
    try:
        # bcrypt 限制密码不能超过72字节
        password_bytes = plain_password.encode('utf-8')
        if len(password_bytes) > 72:
            password_bytes = password_bytes[:72]
        
        # 先尝试直接使用 bcrypt 验证（更可靠）
        try:
            hash_bytes = hashed_password.encode('utf-8')
            return bcrypt.checkpw(password_bytes, hash_bytes)
        except (ValueError, TypeError):
            # 如果直接验证失败，尝试使用 passlib（兼容旧格式）
            plain_password_str = password_bytes.decode('utf-8', errors='ignore')
            return pwd_context.verify(plain_password_str, hashed_password)
    except Exception as e:
        logger.debug(f"passlib 验证失败: {str(e)}")
        try:
            # 如果是旧的 SHA-256 哈希，直接比较
            if len(hashed_password) == 64:  # SHA-256 哈希长度
                sha256_hash = hashlib.sha256(plain_password.encode()).hexdigest()
                if sha256_hash == hashed_password:
                    # 密码验证成功，返回 True 以便后续迁移到 bcrypt
                    logger.info("使用旧 SHA-256 哈希验证成功")
                    return True
        except Exception as e:
            logger.debug(f"SHA-256 验证失败: {str(e)}")
        return False

def get_password_hash(password: str) -> str:
    """获取密码哈希值
    
    bcrypt 限制密码长度不能超过72字节，如果超过则截断
    直接使用 bcrypt 库以避免 passlib 初始化问题
    """
    if not password:
        raise ValueError("密码不能为空")
    
    # bcrypt 限制密码不能超过72字节
    password_bytes = password.encode('utf-8')
    original_length = len(password_bytes)
    
    if original_length > 72:
        logger.warning(f"密码长度 {original_length} 字节超过72字节限制，将截断为72字节")
        password_bytes = password_bytes[:72]
    
    # 直接使用 bcrypt 库生成哈希，避免 passlib 的初始化问题
    try:
        # 生成 salt 并哈希密码
        salt = bcrypt.gensalt()
        hash_bytes = bcrypt.hashpw(password_bytes, salt)
        # 转换为字符串（passlib 格式兼容）
        hash_str = hash_bytes.decode('utf-8')
        logger.debug(f"密码哈希生成成功，原始长度: {original_length} 字节")
        return hash_str
    except Exception as e:
        logger.error(f"密码哈希生成失败: {str(e)}")
        # 如果直接使用 bcrypt 失败，尝试使用 passlib（可能会失败，但至少尝试了）
        try:
            password_str = password_bytes.decode('utf-8', errors='ignore')
            return pwd_context.hash(password_str)
        except Exception as e2:
            logger.error(f"使用 passlib 也失败: {str(e2)}")
            raise ValueError(f"密码处理失败: {str(e2)}")

def migrate_password_hash(db: Session, user: User, plain_password: str) -> None:
    """迁移密码哈希到新的算法"""
    try:
        logger.info(f"开始迁移用户 {user.username} 的密码哈希")
        # bcrypt 限制密码不能超过72字节
        password_bytes = plain_password.encode('utf-8')
        if len(password_bytes) > 72:
            password_bytes = password_bytes[:72]
            plain_password = password_bytes.decode('utf-8', errors='ignore')
        # 使用 bcrypt 生成新的哈希值
        new_hash = pwd_context.hash(plain_password)
        # 更新用户的密码哈希
        user.password_hash = new_hash
        db.commit()
        logger.info(f"用户 {user.username} 的密码哈希迁移成功")
    except Exception as e:
        db.rollback()
        logger.error(f"用户 {user.username} 的密码哈希迁移失败: {str(e)}")
        raise e

def create_access_token(data: dict, expires_delta: Optional[timedelta] = None) -> str:
    """创建访问令牌"""
    to_encode = data.copy()
    if expires_delta:
        expire = datetime.utcnow() + expires_delta
    else:
        expire = datetime.utcnow() + timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    to_encode.setdefault("jti", str(uuid.uuid4()))
    to_encode.update({"exp": expire})
    encoded_jwt = jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)
    return encoded_jwt

async def get_current_user(token: str = Depends(oauth2_scheme), db: Session = Depends(get_db)) -> User:
    """获取当前用户"""
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="无效的认证凭据",
        headers={"WWW-Authenticate": "Bearer"},
    )
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        username: str = payload.get("sub")
        if username is None:
            raise credentials_exception
        if is_jti_revoked(payload.get("jti"), db=db):
            raise credentials_exception
        token_data = TokenData(username=username)
    except JWTError:
        raise credentials_exception
    
    user = db.query(User).filter(User.username == token_data.username).first()
    if user is None:
        raise credentials_exception
    if (user.status or "").lower() != "active":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="账号已被禁用或未激活",
        )
    return user


async def get_current_user_optional(
    token: Optional[str] = Depends(oauth2_scheme_optional),
    db: Session = Depends(get_db),
) -> Optional[User]:
    """获取当前用户（可选，无 token 时返回 None）"""
    if not token:
        return None
    try:
        return await get_current_user(token, db)
    except HTTPException:
        return None

async def get_current_admin(token: str = Depends(oauth2_scheme), db: Session = Depends(get_db)) -> Admin:
    """获取当前管理员"""
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="无效的管理员认证凭据",
        headers={"WWW-Authenticate": "Bearer"},
    )
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        username: str = payload.get("sub")
        is_admin: bool = payload.get("is_admin", False)
        if username is None or not is_admin:
            raise credentials_exception
        if is_jti_revoked(payload.get("jti"), db=db):
            raise credentials_exception
        token_data = TokenData(username=username, is_admin=True)
    except JWTError:
        raise credentials_exception
    
    admin = db.query(Admin).filter(Admin.username == token_data.username).first()
    if admin is None:
        raise credentials_exception
    return admin


AuthUserOrAdmin = Union[User, Admin]


async def get_current_user_or_admin(
    token: str = Depends(oauth2_scheme),
    db: Session = Depends(get_db),
) -> AuthUserOrAdmin:
    """前台用户 JWT 或管理端管理员 JWT（is_admin=true）均可，用于同一套只读接口。"""
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="无效的认证凭据",
        headers={"WWW-Authenticate": "Bearer"},
    )
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        username: str = payload.get("sub")
        if username is None:
            raise credentials_exception
        if is_jti_revoked(payload.get("jti"), db=db):
            raise credentials_exception
        is_admin: bool = payload.get("is_admin", False)
    except JWTError:
        raise credentials_exception

    if is_admin:
        admin = db.query(Admin).filter(Admin.username == username).first()
        if admin is None:
            raise credentials_exception
        return admin

    user = db.query(User).filter(User.username == username).first()
    if user is None:
        raise credentials_exception
    if (user.status or "").lower() != "active":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="账号已被禁用或未激活",
        )
    return user


def authenticate_user(db: Session, username: str, password: str) -> Optional[User]:
    """验证用户"""
    query = db.query(User).filter(User.username == username)
    user = query.first()
    if not user:
        logger.warning(f"用户不存在: {username}")
        return None
    
    # 验证密码
    if verify_password(password, user.password_hash):
        # 如果是旧的 SHA-256 哈希，迁移到 bcrypt
        if len(user.password_hash) == 64:  # SHA-256 哈希长度
            try:
                logger.info(f"检测到用户 {username} 使用旧密码哈希，开始迁移")
                migrate_password_hash(db, user, password)
            except Exception as e:
                # 记录错误但不影响登录
                logger.error(f"用户 {username} 的密码迁移失败: {str(e)}")
        return user
    
    logger.warning(f"用户 {username} 密码验证失败")
    return None

def authenticate_admin(db: Session, username: str, password: str) -> Optional[Admin]:
    """验证管理员"""
    try:
        # 检查数据库连接
        if db is None:
            logger.error("数据库连接为空")
            return None
            
        # 查询管理员
        admin = db.query(Admin).filter(Admin.username == username).first()
        
        if admin is None:
            logger.warning(f"管理员用户 {username} 不存在")
            return None
            
        # 验证密码
        if not verify_password(password, admin.password_hash):
            logger.warning(f"管理员 {username} 密码验证失败")
            return None
            
        logger.info(f"管理员 {username} 认证成功")
        return admin
        
    except Exception as e:
        logger.error(f"管理员认证过程中发生错误: {e}")
        return None

async def get_current_admin_user(token: str = Depends(oauth2_scheme), db: Session = Depends(get_db)) -> User:
    """获取当前管理员用户
    
    这个函数用于验证当前用户是否是管理员，并返回用户对象。
    它首先验证JWT令牌，然后检查用户是否具有管理员权限。
    """
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="无效的管理员认证凭据",
        headers={"WWW-Authenticate": "Bearer"},
    )
    
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        username: str = payload.get("sub")
        is_admin: bool = payload.get("is_admin", False)
        
        if username is None or not is_admin:
            raise credentials_exception
        if is_jti_revoked(payload.get("jti"), db=db):
            raise credentials_exception
            
        token_data = TokenData(username=username, is_admin=True)
    except JWTError:
        raise credentials_exception
    
    # 获取用户对象
    user = db.query(User).filter(User.username == token_data.username).first()
    if user is None:
        raise credentials_exception
        
    # 验证用户是否是管理员
    admin = db.query(Admin).filter(Admin.username == token_data.username).first()
    if admin is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="需要管理员权限"
        )
    
    return user 