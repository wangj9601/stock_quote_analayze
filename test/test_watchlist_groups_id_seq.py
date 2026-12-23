"""watchlist_groups.id 必须有序列，否则新建分组会因 NULL id 失败。"""
from pathlib import Path

from sqlalchemy import text


ROOT = Path(__file__).resolve().parents[1]


def test_alembic_revision_restores_watchlist_groups_id_sequence():
    versions = ROOT / "alembic" / "versions"
    hits = []
    for path in versions.glob("*.py"):
        text_body = path.read_text(encoding="utf-8")
        if "watchlist_groups" in text_body and ("nextval" in text_body or "SERIAL" in text_body or "IDENTITY" in text_body):
            hits.append(path.name)
    assert hits, "应有 Alembic revision 为 watchlist_groups.id 补序列"


def test_watchlist_groups_id_has_serial_sequence():
    from backend_api.database import SessionLocal

    db = SessionLocal()
    try:
        seq = db.execute(text("SELECT pg_get_serial_sequence('watchlist_groups', 'id')")).scalar()
        default = db.execute(
            text(
                """
                SELECT column_default
                FROM information_schema.columns
                WHERE table_schema = 'public'
                  AND table_name = 'watchlist_groups'
                  AND column_name = 'id'
                """
            )
        ).scalar()
        assert seq, "watchlist_groups.id 应绑定序列"
        assert default and "nextval" in str(default), "watchlist_groups.id 默认值应取序列"
    finally:
        db.close()
