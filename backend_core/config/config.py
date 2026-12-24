# 配置文件：含各个模块的配置信息，优先从项目根目录 .env 读取（有 python-dotenv 时）

import os
from pathlib import Path

try:
    from dotenv import load_dotenv
except ImportError:
    load_dotenv = None  # 生产环境可无 python-dotenv，依赖系统环境变量

# 项目根目录
ROOT_DIR = Path(__file__).parent.parent.parent
if load_dotenv is not None:
    # 不覆盖已有环境变量：生产由 systemd EnvironmentFile(shared/.env) 注入，
    # 若 release 里误带开发机 .env（如端口 5446），override=True 会把生产配置冲掉。
    load_dotenv(ROOT_DIR / ".env", override=False)

def _env(key: str, default: str = "") -> str:
    return (os.getenv(key) or default).strip()

def _env_int(key: str, default: int) -> int:
    try:
        return int(os.getenv(key, str(default)))
    except ValueError:
        return default

def _env_bool(key: str, default: bool = True) -> bool:
    v = (os.getenv(key) or "").strip().lower()
    if not v:
        return default
    return v in ("1", "true", "yes", "y", "on")

# ETF 总开关：false 时停止定时/管理端采集，并隐藏选股页「全部ETF」等选项（默认 true，兼容现有行为）
ENABLE_ETF = _env_bool("ENABLE_ETF", True)


def is_etf_enabled() -> bool:
    """运行时读取 ENABLE_ETF（进程内改 env 时也能生效）。"""
    return _env_bool("ENABLE_ETF", True)

# 数据库目录 - 使用相对路径
DB_DIR = ROOT_DIR / 'database'
DB_DIR.mkdir(parents=True, exist_ok=True)

# Tushare 配置（从 .env 读取，未设置则用默认）
TUSHARE_CONFIG = {
    'token': _env('TUSHARE_TOKEN', ''),
    'max_retries': _env_int('TUSHARE_MAX_RETRIES', 3),
    'timeout': _env_int('TUSHARE_TIMEOUT', 30),
}

# 数据采集器配置
DATA_COLLECTORS = {
    'tushare': {
        'max_retries': _env_int('TUSHARE_MAX_RETRIES', 3),
        'retry_delay': _env_int('TUSHARE_RETRY_DELAY', 5),
        'timeout': _env_int('TUSHARE_TIMEOUT', 30),
        'log_dir': str(ROOT_DIR / 'logs'),
        'db_file': str(DB_DIR / 'stock_analysis.db'),
        'max_connection_errors': _env_int('TUSHARE_MAX_CONNECTION_ERRORS', 10),
        'token': TUSHARE_CONFIG['token'],
    },
    'akshare': {
        'max_retries': _env_int('AKSHARE_MAX_RETRIES', 3),
        'retry_delay': _env_int('AKSHARE_RETRY_DELAY', 5),
        'timeout': _env_int('AKSHARE_TIMEOUT', 30),
        'log_dir': str(ROOT_DIR / 'logs'),
        'db_file': str(DB_DIR / 'stock_analysis.db'),
        'max_connection_errors': _env_int('AKSHARE_MAX_CONNECTION_ERRORS', 10),
        'proxy_pool': [],
        'random_delay_range': (1, 3),
        'ssl_verify': os.getenv('AKSHARE_SSL_VERIFY', 'false').lower() in ('true', '1', 'yes'),
        'use_fallback_sources': os.getenv('AKSHARE_USE_FALLBACK_SOURCES', 'true').lower() in ('true', '1', 'yes'),
        'batch_size': _env_int('AKSHARE_REALTIME_BATCH_SIZE', 500),
    },
    'westock': {
        'enabled': _env_bool('WESTOCK_FALLBACK_ENABLED', True),
        'cli_cmd': _env('WESTOCK_CLI_CMD', 'westock-data-clawhub'),
        'use_npx': _env_bool('WESTOCK_USE_NPX', True),
        'timeout': _env_int('WESTOCK_TIMEOUT', 30),
        'max_retries': _env_int('WESTOCK_MAX_RETRIES', 2),
        'retry_delay': _env_int('WESTOCK_RETRY_DELAY', 2),
        'max_calls_per_run': _env_int('WESTOCK_MAX_CALLS_PER_RUN', 50),
        'log_dir': str(ROOT_DIR / 'logs'),
    }
}

# 创建必要的目录（日志统一到项目根 logs/）
for dir_path in [
    ROOT_DIR / 'logs',
    ROOT_DIR / 'backend_core' / 'data',
    ROOT_DIR / 'backend_core' / 'models'
]:
    dir_path.mkdir(parents=True, exist_ok=True)