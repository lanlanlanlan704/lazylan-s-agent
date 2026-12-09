# 本地知识库测试：关键词命中、排序和未命中。

from app.agent import knowledge


def test_abb_lab_is_found():
    docs = knowledge.search("C1 楼的 ABB 机器人实验室在哪个房间？")
    assert docs
    assert docs[0]["doc_id"] == "doc-001"
    assert "442" in docs[0]["content"]


def test_building_codes_are_found():
    docs = knowledge.search("小和山校区有哪些楼")
    assert any(doc["doc_id"] == "doc-001" for doc in docs)


def test_out_of_scope_returns_empty():
    assert knowledge.search("明天食堂的糖醋排骨多少钱？") == []


def test_limit_restricts_results():
    docs = knowledge.search("C1 楼 ABB 实验室 楼宇代码", limit=1)
    assert len(docs) == 1


def test_2026_admission_scores_are_found():
    """2026 年浙江分专业分数放在知识库里，问具体专业时要能命中。"""
    docs = knowledge.search("2026 年浙江科技大学计算机科学与技术多少分")

    assert any(doc["doc_id"] == "doc-003" for doc in docs)
    content = next(doc["content"] for doc in docs if doc["doc_id"] == "doc-003")
    assert "587 分 / 69174 位" in content


def test_dorm_info_is_restricted_to_campus(monkeypatch):
    """宿舍内部信息只对校内账号可见，游客和未识别身份都拿不到。"""
    monkeypatch.setenv("KNOWLEDGE_BACKEND", "keyword")
    question = "西和十三栋宿舍研究生男生住几楼"

    campus = knowledge.search(question, role="student")
    assert any(doc["doc_id"] == "doc-004" for doc in campus)

    assert not any(
        doc["doc_id"] == "doc-004" for doc in knowledge.search(question, role="visitor")
    )
    assert not any(doc["doc_id"] == "doc-004" for doc in knowledge.search(question))
