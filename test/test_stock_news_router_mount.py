"""个股综合资讯路由必须挂到主应用，否则 /api/stock/news/news_combined 会 404。"""
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
MAIN_PY = ROOT / "backend_api" / "main.py"


def test_main_imports_and_includes_stock_news_router():
    text = MAIN_PY.read_text(encoding="utf-8")
    assert "from .stock.stock_news import router as stock_news_router" in text, (
        "main.py 应导入 stock_news_router"
    )
    assert "_include_router(app, stock_news_router" in text, (
        "main.py 应注册 stock_news_router"
    )


def test_stock_news_router_exposes_combined_endpoint():
    from backend_api.stock.stock_news import router

    paths = {getattr(r, "path", "") for r in router.routes}
    assert router.prefix == "/api/stock/news"
    assert "/api/stock/news/news_combined" in paths
