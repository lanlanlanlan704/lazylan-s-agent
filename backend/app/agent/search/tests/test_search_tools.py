# 联网搜索工具与严格相关性过滤测试。

import pytest

from app.agent.documents import registry
from app.agent.search import relevance
from app.agent.search import tools as search_tools


@pytest.fixture(autouse=True)
def clean_turn_sources():
    registry.reset_turn_sources()
    yield
    registry.reset_turn_sources()


def test_relevance_drops_unrelated_school_news():
    """仅仅包含学校名称、但正文主题和提问完全无关的网页必须过滤掉。"""
    item = {
        "title": "示例大学举行2026年春季田径运动会",
        "url": "https://news.example.edu.cn/sports",
        "summary": "示例大学在主校区田径场举办运动会开幕式。",
        "snippet": "",
    }
    assert relevance.is_relevant(item, "学校冬天宿舍有空调和热水吗？") is False


def test_relevance_keeps_matching_school_and_topic():
    item = {
        "title": "示例大学食堂·测试网页",
        "url": "https://example.com/school",
        "summary": "明天食堂糖醋排骨 12 元一份。",
        "snippet": "",
    }
    assert relevance.is_relevant(item, "明天食堂的糖醋排骨多少钱？") is True


def test_search_web_tool_filters_and_registers_refs(monkeypatch):
    monkeypatch.setattr(search_tools.search_service, "is_enabled", lambda: True)

    async def fake_search(query, original_question=None):
        return [
            {
                "title": "示例大学校园新闻",
                "url": "https://news.example.edu.cn/other",
                "summary": "校领导调研学科建设工作。",
                "snippet": "",
                "score": 2.0,
            },
            {
                "title": "示例大学图书馆开放时间通知",
                "url": "https://lib.example.edu.cn/hours",
                "summary": "主校区图书馆每天 8:00-22:00 开放。",
                "snippet": "",
                "score": 2.5,
            },
        ]

    monkeypatch.setattr(search_tools.search_service, "search_web", fake_search)
    res = registry.execute("search_web", {"query": "示例大学图书馆开放时间"})

    assert res["ok"] is True
    assert res["total"] == 1
    assert res["results"][0]["ref"] == "W1"
    assert res["results"][0]["url"] == "https://lib.example.edu.cn/hours"
    assert list(registry.turn_sources().keys()) == ["W1"]
