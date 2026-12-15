import os
import sys
import subprocess
from pathlib import Path

root_dir = os.path.dirname(os.path.abspath(__file__))


def _reconfigure_stdio_utf8() -> None:
    if sys.platform != "win32":
        return
    for _stream in (sys.stdout, sys.stderr):
        _fn = getattr(_stream, "reconfigure", None)
        if callable(_fn):
            try:
                _fn(encoding="utf-8", errors="replace")
            except Exception:
                pass

# 轻量读取 .env 文件并写入 env（不覆盖已存在环境变量）
def _load_dotenv_into_env(env: dict, dotenv_path: str) -> None:
    try:
        p = Path(dotenv_path)
        if not p.exists() or not p.is_file():
            return
        for raw in p.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip()
            v = v.strip().strip('"').strip("'")
            if k and k not in env:
                env[k] = v
    except Exception:
        return


def _is_production_env(env: dict) -> bool:
    v = (env.get("ENVIRONMENT") or env.get("VITE_ENVIRONMENT") or env.get("APP_ENV") or "").strip().lower()
    return v in ("prod", "production", "release")


def _truthy(val) -> bool:
    return (val or "").strip().lower() in ("1", "true", "yes", "on")


def _should_auto_db_migrate(env: dict) -> bool:
    """本地/开发默认自动 Alembic；生产默认跳过（发布脚本已 upgrade）。

    覆盖方式：
      AUTO_DB_MIGRATE=1 / 0
      SKIP_DB_INIT=1      （与 backend_api/start.py 同语义，强制跳过）
    """
    if _truthy(env.get("SKIP_DB_INIT")):
        return False
    explicit = (env.get("AUTO_DB_MIGRATE") or "").strip().lower()
    if explicit in ("1", "true", "yes", "on"):
        return True
    if explicit in ("0", "false", "no", "off"):
        return False
    # 未显式配置：仅非生产自动升级（补上 smc_structure_events 等新 revision）
    return not _is_production_env(env)


def _ensure_db_schema() -> bool:
    """启动前把库升到 Alembic head（委托根部 init_db.py）。"""
    try:
        import init_db as init_db_module
    except ImportError as exc:
        print(f"[ERROR] 无法导入 init_db: {exc}")
        return False
    rc = init_db_module.main(["--yes"])
    if rc != 0:
        print(f"[ERROR] 数据库迁移失败（退出码 {rc}），详见 logs/init_db.log")
        return False
    return True


def _listen_host(env: dict) -> str:
    """未设置 BIND_HOST 时仍听 0.0.0.0，避免改变现有 Windows / CentOS 行为。"""
    host = (env.get("BIND_HOST") or "").strip()
    return host or "0.0.0.0"


def _windows_excluded_tcp_ranges() -> list[tuple[int, int]]:
    """读取 Windows TCP excludedportrange（Hyper-V/WinNAT 常占用一段，导致 WinError 10013）。"""
    if sys.platform != "win32":
        return []
    try:
        out = subprocess.check_output(
            ["netsh", "interface", "ipv4", "show", "excludedportrange", "protocol=tcp"],
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except Exception:
        return []
    ranges: list[tuple[int, int]] = []
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0].isdigit() and parts[1].isdigit():
            ranges.append((int(parts[0]), int(parts[1])))
    return ranges


def _port_in_excluded_ranges(port: int, ranges: list[tuple[int, int]]) -> tuple[int, int] | None:
    for start, end in ranges:
        if start <= port <= end:
            return start, end
    return None


def _can_bind_port(host: str, port: int) -> tuple[bool, str | None]:
    import socket

    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((host if host != "0.0.0.0" else "0.0.0.0", port))
        return True, None
    except OSError as exc:
        return False, str(exc)
    finally:
        sock.close()


def _preflight_listen(host: str, port: int) -> bool:
    """启动前探测端口；Windows 排除端口给出可操作提示。"""
    ok, err = _can_bind_port(host, port)
    if ok:
        return True

    print(f"[ERROR] 无法绑定 {host}:{port} — {err}")
    if sys.platform == "win32":
        hit = _port_in_excluded_ranges(port, _windows_excluded_tcp_ranges())
        if hit:
            start, end = hit
            print(
                f"[HINT] 端口 {port} 落在 Windows 保留区间 {start}-{end} "
                f"（常见于 Hyper-V / WinNAT），会触发 WinError 10013。"
            )
            print("[HINT] 方案 A（推荐，保留 5000）: 以管理员打开 PowerShell 后执行:")
            print(f"         powershell -ExecutionPolicy Bypass -File \"{os.path.join(root_dir, 'scripts', 'reclaim_backend_port.ps1')}\" -Port {port}")
            print("[HINT] 方案 B: 在 .env 将 BACKEND_PORT 改为未保留端口（如 5050/5200），并同步前端/admin 代理。")
            return False
        if "10013" in (err or ""):
            print("[HINT] WinError 10013：权限或系统保留端口。可换 BACKEND_PORT，或以管理员排查防火墙/Hyper-V。")
    return False


# Ensure PYTHONPATH includes root and backend_api
env = os.environ.copy()
_load_dotenv_into_env(env, os.path.join(root_dir, ".env"))
current_path = env.get("PYTHONPATH", "")
# Add root dir and backend_api dir to PYTHONPATH
env["PYTHONPATH"] = f"{root_dir}{os.pathsep}{os.path.join(root_dir, 'backend_api')}{os.pathsep}{current_path}"

if __name__ == "__main__":
    _reconfigure_stdio_utf8()
    from timestamp_stdio import install_timestamp_prefix_stdio

    install_timestamp_prefix_stdio()
    # Windows 服务/NSSM 下 stdout 常为 GBK，勿用 emoji，否则 UnicodeEncodeError 会直接退出
    print("[START] 启动股票分析系统后端服务...")
    print(f"[PATH] Working Directory: {root_dir}")
    print(f"[PATH] PYTHONPATH 已包含: {root_dir} 与 backend_api")
    is_prod = _is_production_env(env)
    port = str(env.get("BACKEND_PORT") or env.get("PORT") or "5000")
    workers = int(env.get("UVICORN_WORKERS") or env.get("BACKEND_WORKERS") or (os.cpu_count() or 2))
    if workers < 1:
        workers = 1
    listen_host = _listen_host(env)
    print(f"[ENV] 运行环境: {'production(多worker)' if is_prod else 'development(--reload)'}")
    print(f"[ENV] 监听: {listen_host}:{port}")

    if not _preflight_listen(listen_host, int(port)):
        raise SystemExit(1)

    if _should_auto_db_migrate(env):
        print("[DB] 启动前自动执行 Alembic（init_db.py --yes）...")
        if not _ensure_db_schema():
            raise SystemExit(1)
    else:
        reason = "SKIP_DB_INIT" if _truthy(env.get("SKIP_DB_INIT")) else (
            "AUTO_DB_MIGRATE=0" if (env.get("AUTO_DB_MIGRATE") or "").strip() else "production"
        )
        print(f"[DB] 已跳过启动时数据库迁移（{reason}）")

    # Use -m uvicorn to avoid import issues and let uvicorn handle reloading properly
    if sys.platform == "win32":
        env.setdefault("PYTHONUTF8", "1")

    _uvicorn_log_cfg = os.path.join(root_dir, "uvicorn_log_timestamp.yaml")
    log_config = None
    if os.path.isfile(_uvicorn_log_cfg):
        try:
            import yaml  # noqa: F401 — uvicorn 加载 YAML 日志配置同样需要 PyYAML
            log_config = _uvicorn_log_cfg
        except ImportError:
            print("[WARN] PyYAML missing; skip --log-config (pip install PyYAML). Using uvicorn default logging.")

    # Windows 上 Click 会把命令行中的 *.xlsx 展开成当前目录里的真实文件。
    # 根目录一旦有两份及以上表格，第二份会变成 uvicorn 的多余参数并直接退出。
    # 开发模式改走进程内 API，排除规则不再经过命令行。
    _reload_excludes = ("*.xls", "*.xlsx", "*.csv", "*.pyc", "*__pycache__*")
    if not is_prod:
        _reload_dirs = [
            os.path.join(root_dir, "backend_api"),
            os.path.join(root_dir, "backend_core"),
        ]
        print(f"[ENV] reload 目录: {', '.join(_reload_dirs)}")
        os.environ.update(env)
        try:
            import uvicorn
            uvicorn.run(
                "backend_api.main:app",
                host=listen_host,
                port=int(port),
                reload=True,
                reload_dirs=_reload_dirs,
                reload_excludes=list(_reload_excludes),
                log_config=log_config,
            )
        except KeyboardInterrupt:
            print("\n[STOP] Service stopped")
        except Exception as e:
            print(f"[ERROR] Failed to start service: {e}")
    else:
        cmd = [sys.executable, "-m", "uvicorn", "backend_api.main:app",
               "--host", listen_host, "--port", port]
        if log_config:
            cmd += ["--log-config", log_config]
        # 生产环境用多 worker 提升并发；注意 workers>1 为多进程（uvicorn 机制）
        cmd += ["--workers", str(workers)]

        try:
            subprocess.run(cmd, env=env, cwd=root_dir)
        except KeyboardInterrupt:
            print("\n[STOP] Service stopped")
        except Exception as e:
            print(f"[ERROR] Failed to start service: {e}")