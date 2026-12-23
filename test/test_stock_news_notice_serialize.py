"""综合资讯公告序列化：StockNoticeReport 没有 to_dict，必须按字段导出。"""
from datetime import datetime
from types import SimpleNamespace


def test_notice_row_to_dict_without_orm_to_dict():
    from backend_api.stock.stock_news import notice_row_to_dict

    row = SimpleNamespace(
        id=9,
        code="600519",
        name="贵州茅台",
        notice_title="2026年三季报",
        notice_type="定期报告",
        publish_date=datetime(2026, 11, 1, 18, 0, 0),
        url="https://example.test/notice.pdf",
    )
    data = notice_row_to_dict(row)
    assert data["id"] == 9
    assert data["code"] == "600519"
    assert data["notice_title"] == "2026年三季报"
    assert data["notice_type"] == "定期报告"
    assert data["url"].endswith("notice.pdf")
    assert "2026-11-01" in str(data["publish_date"])
