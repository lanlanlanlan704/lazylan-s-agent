# 文档生成（第二期）测试：创建类工具、生成模式工具清单、生成编排的收尾逻辑。

import asyncio
import io
import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.agent.documents import registry, service, store, tools  # noqa: F401  导入即注册
from app.agent.documents.router import register_error_handlers, router as files_router
from app.auth.router import router as auth_router

app = FastAPI()
app.include_router(auth_router)
app.include_router(files_router)
register_error_handlers(app)  # 业务异常统一翻译成响应壳

USER = {"user_id": "u-001", "username": "admin"}
OTHER = {"user_id": "u-003", "username": "222608854005"}


def _as(user: dict) -> None:
    registry.set_current_user(user["user_id"])


def _create(name: str, ext: str = "docx") -> str:
    """用注册表创建一个空文档，返回 file_id。"""
    _as(USER)
    args: dict = {"filename": name}
    if ext == "xlsx":
        args["sheets"] = []  # 空列表 = 保留默认工作表
    result = registry.execute(f"{ext}_create", args)
    assert result["ok"] is True, result
    return result["file_id"]


def _sse_events(text: str) -> list[tuple[str, dict]]:
    events = []
    for block in text.split("\n\n"):
        name = ""
        data = None
        for line in block.split("\n"):
            if line.startswith("event: "):
                name = line[7:]
            elif line.startswith("data: "):
                data = json.loads(line[6:])
        if name:
            events.append((name, data))
    return events


# ---------------------------------------------------------------- 注册表与工具


def test_generate_mode_exposes_only_create_tools():
    names = {
        spec["function"]["name"]
        for spec in registry.openai_tools(service.GENERATE_TOOL_NAMES)
    }
    assert names == set(service.GENERATE_TOOL_NAMES)
    # 生成只给批量写入工具，单条版本会诱导模型一条一条地写，白白消耗步数
    assert "docx_add_section" not in names
    # PPT 改走 ppt-master 的 CLI，清单里只应有这几个工具，没有 python-pptx 的拼版工具
    assert {name for name in names if name.startswith("pptx_")} == {
        "pptx_skill_doc",
        "pptx_skill_run",
        "pptx_write_file",
        "pptx_write_pages",
        "pptx_render",
    }


def test_edit_mode_excludes_create_tools():
    edit_names = set(service._edit_tool_names())

    # 生成类整体挡住，只有 pptx_skill_doc 例外：改 PPT 前要读技能里的编辑规范
    assert edit_names.isdisjoint(set(service.GENERATE_TOOL_NAMES) - {"pptx_skill_doc"})
    assert "pptx_skill_doc" in edit_names
    assert "read_document" in edit_names
    assert "docx_replace_text" in edit_names
    # 单条追加在"修改已有文档"的场景仍然合理，保留给编辑模式
    assert "docx_add_section" in edit_names


def test_created_files_are_reset_each_turn():
    registry.begin_turn()
    registry.remember_created("F-1")
    assert registry.created_files() == ["F-1"]

    registry.begin_turn()
    assert registry.created_files() == []


def test_docx_create_registers_generated_file(tmp_path):
    file_id = _create("实验室通知")
    row = store.get_owned(file_id, USER["user_id"])

    assert row is not None
    assert row["original_name"] == "实验室通知.docx"
    assert row["ext"] == "docx"
    assert row["source"] == "generated"
    assert row["parent_file_id"] is None
    assert row["size"] > 0


def test_docx_create_keeps_existing_suffix():
    file_id = _create("周报.docx")
    assert store.get_owned(file_id, USER["user_id"])["original_name"] == "周报.docx"


def test_docx_add_section_writes_heading_and_paragraphs():
    file_id = _create("通知")
    result = registry.execute(
        "docx_add_section",
        {"file_id": file_id, "heading": "一、时间安排", "paragraphs": ["周一集合", "  ", "周二总结"]},
    )
    assert result["ok"] is True, result

    from docx import Document

    doc = Document(store.get_owned(file_id, USER["user_id"])["path"])
    texts = [paragraph.text for paragraph in doc.paragraphs if paragraph.text.strip()]
    assert "一、时间安排" in texts
    assert "周一集合" in texts
    assert "周二总结" in texts


def test_docx_add_table_writes_rows():
    file_id = _create("清单")
    result = registry.execute(
        "docx_add_table",
        {
            "file_id": file_id,
            "headers": ["房间", "负责人"],
            "rows": [["C1-442", "张老师"], ["C2-201", "李老师"]],
        },
    )
    assert result["ok"] is True, result

    from docx import Document

    doc = Document(store.get_owned(file_id, USER["user_id"])["path"])
    assert len(doc.tables) == 1
    table = doc.tables[0]
    assert len(table.rows) == 3
    assert [cell.text for cell in table.rows[0].cells] == ["房间", "负责人"]
    assert [cell.text for cell in table.rows[2].cells] == ["C2-201", "李老师"]


def test_xlsx_create_makes_sheets_and_write_block():
    file_id = _create("台账", "xlsx")
    from openpyxl import load_workbook

    path = store.get_owned(file_id, USER["user_id"])["path"]
    assert load_workbook(path).sheetnames == ["Sheet"]

    result = registry.execute(
        "xlsx_create",
        {"filename": "设备台账", "sheets": ["设备清单", "统计"]},
    )
    assert result["ok"] is True, result
    workbook_path = store.get_owned(result["file_id"], USER["user_id"])["path"]
    assert load_workbook(workbook_path).sheetnames == ["设备清单", "统计"]

    written = registry.execute(
        "xlsx_write_block",
        {
            "file_id": result["file_id"],
            "sheet": "设备清单",
            "start_cell": "B2",
            "rows": [["编号", "状态"], ["A1-F2-AC-001", "online"]],
        },
    )
    assert written["ok"] is True, written

    wb = load_workbook(workbook_path)
    ws = wb["设备清单"]
    assert ws["B2"].value == "编号"
    assert ws["C3"].value == "online"

    # 工作表不存在时回灌错误，而不是抛异常
    missing = registry.execute(
        "xlsx_write_block",
        {"file_id": result["file_id"], "sheet": "不存在", "start_cell": "A1", "rows": [["x"]]},
    )
    assert missing["ok"] is False




def test_docx_add_sections_writes_all_sections():
    file_id = _create("通知")
    result = registry.execute(
        "docx_add_sections",
        {
            "file_id": file_id,
            "sections": [
                {"heading": "一、时间", "paragraphs": ["甲", "乙"]},
                {"heading": "二、地点", "paragraphs": ["丙"]},
            ],
        },
    )
    assert result["ok"] is True, result

    from docx import Document

    doc = Document(store.get_owned(file_id, USER["user_id"])["path"])
    texts = [paragraph.text for paragraph in doc.paragraphs if paragraph.text.strip()]
    # 正文前面是扉页（校名 + 姓名/学号/年级/学院），这里只校验正文部分
    assert texts[-5:] == ["一、时间", "甲", "乙", "二、地点", "丙"]


def test_generated_file_is_private_to_owner():
    file_id = _create("私有")
    _as(OTHER)

    result = registry.execute("docx_add_section", {"file_id": file_id, "heading": "x", "paragraphs": ["y"]})
    assert result["ok"] is False
    assert "无权访问" in result["error"]


def test_create_requires_user_context():
    registry.set_current_user("")
    result = registry.execute("docx_create", {"filename": "无主"})
    assert result["ok"] is False


# ---------------------------------------------------------------- 生成编排


def _fake_run(events: list[dict], before=None):
    """构造一个假的 run_turn：先执行 before()，再按顺序吐出事件。"""

    async def runner(messages, tools=None):
        if before is not None:
            before()
        for event in events:
            yield event

    return runner


async def _collect(question: str = "写一份通知") -> list[dict]:
    events = []
    async for event in service.generate(USER, question):
        events.append(event)
    return events


def _run(coro) -> list[dict]:
    """同步用例里跑异步编排：项目没有 pytest-asyncio，统一用 asyncio.run。"""
    return asyncio.run(coro)


def test_generate_returns_created_file(monkeypatch, tmp_path):
    monkeypatch.setattr(
        service,
        "run_turn",
        _fake_run(
            [
                {"event": "token", "data": {"text": "正在生成"}},
                {
                    "event": "done",
                    "data": {"text": "已生成《实验室通知》", "steps": 2},
                },
            ],
            before=lambda: registry.execute("docx_create", {"filename": "实验室通知"}),
        ),
    )

    events = _run(_collect())
    kinds = [event["event"] for event in events]
    assert kinds[0] == "token"
    assert kinds[-1] == "done"

    done = events[-1]["data"]
    file = done["file"]
    assert file is not None
    assert file["source"] == "generated"
    assert file["parent_file_id"] is None
    assert done["summary"] == "已生成《实验室通知》"

    # 收尾时按磁盘实际大小校正
    row = store.get_owned(file["file_id"], USER["user_id"])
    assert file["size"] == row["size"]


def test_generate_without_file_returns_null(monkeypatch):
    monkeypatch.setattr(
        service,
        "run_turn",
        _fake_run([{"event": "done", "data": {"text": "你好，需要做什么文档？", "steps": 1}}]),
    )

    events = _run(_collect("你好"))
    assert events[-1]["data"]["file"] is None
    assert store.list_files(USER["user_id"], 20)[0] == []


def test_generate_error_discards_created_file(monkeypatch):
    created: list[str] = []

    def make() -> None:
        created.append(registry.execute("docx_create", {"filename": "半成品"})["file_id"])

    monkeypatch.setattr(
        service,
        "run_turn",
        _fake_run([{"event": "error", "data": {"message": "AI 服务暂时不可用"}}], before=make),
    )

    events = _run(_collect())
    assert events[-1]["event"] == "error"
    # 步数/模型异常收尾：空壳不能留在库里和磁盘上
    assert store.get_owned(created[0], USER["user_id"]) is None


def test_generate_passes_create_tools(monkeypatch):
    """生成模式只把创建类工具交给模型，且系统提示里说明了三种格式的分流。"""
    captured: dict = {}

    async def runner(messages, tools=None):
        captured["names"] = [spec["function"]["name"] for spec in (tools or [])]
        captured["system"] = messages[0]["content"]
        yield {"event": "done", "data": {"text": "ok", "steps": 1}}

    monkeypatch.setattr(service, "run_turn", runner)
    _run(_collect())

    assert captured["names"] == service.GENERATE_TOOL_NAMES
    assert "演示文稿流程" in captured["system"]


def test_generate_includes_knowledge_base(monkeypatch):
    """生成文档时把命中的知识库内容作为系统消息交给模型。"""
    captured: dict = {}

    async def runner(messages, tools=None):
        captured["messages"] = messages
        yield {"event": "done", "data": {"text": "ok", "steps": 1}}

    monkeypatch.setattr(service, "run_turn", runner)
    monkeypatch.setattr(
        service.knowledge,
        "search",
        lambda question, role=None, department_id=None, user_grade=None: [
            {
                "doc_id": "doc-004",
                "title": "西和十三栋研究生宿舍信息",
                "content": "2026 级计算机系研究生男生住在六楼。",
            }
        ],
    )

    _run(_collect("写一份西和十三栋宿舍通知"))

    systems = [item["content"] for item in captured["messages"] if item["role"] == "system"]
    assert any("知识库内容" in text and "六楼" in text for text in systems)


def test_generate_pptx_also_includes_knowledge(monkeypatch):
    """PPT 走同一条 generate 编排，也会带上命中的知识库内容。"""
    captured: dict = {}

    async def runner(messages, tools=None):
        captured["messages"] = messages
        yield {"event": "done", "data": {"text": "ok", "steps": 1}}

    async def collect():
        return [
            event
            async for event in service.generate(
                USER, "做一份西和十三栋宿舍的PPT", output_type="pptx"
            )
        ]

    monkeypatch.setattr(service, "run_turn", runner)
    monkeypatch.setattr(
        service.knowledge,
        "search",
        lambda question, role=None, department_id=None, user_grade=None: [
            {
                "doc_id": "doc-004",
                "title": "西和十三栋研究生宿舍信息",
                "content": "2026 级计算机系研究生男生住在六楼，门禁刷一卡通。",
            }
        ],
    )

    _run(collect())

    systems = [item["content"] for item in captured["messages"] if item["role"] == "system"]
    assert any("知识库内容" in text and "六楼" in text for text in systems)
    assert any("演示文稿流程" in text for text in systems)


def test_generate_disabled(monkeypatch):
    monkeypatch.setenv("DOC_GEN_ENABLED", "0")
    with pytest.raises(service.DocumentError) as exc:
        _run(_collect("写一份通知"))
    assert exc.value.code == 1005


# ---------------------------------------------------------------- 接口


@pytest.fixture
def client():
    return TestClient(app)


def _headers(client) -> dict:
    resp = client.post("/api/v1/auth/login", json={"username": "admin", "password": "123456"})
    return {"Authorization": f"Bearer {resp.json()['data']['token']}"}


def test_generate_route_requires_login(client):
    body = client.post("/api/v1/agent/files/generate", json={"question": "写一份通知"}).json()
    assert body["code"] == 1002


def test_generate_route_rejects_empty_question(client):
    body = client.post(
        "/api/v1/agent/files/generate",
        headers=_headers(client),
        json={"question": "   "},
    ).json()
    assert body["code"] == 1001


def test_generate_route_streams_done(client, monkeypatch):
    monkeypatch.setattr(
        service,
        "run_turn",
        _fake_run(
            [{"event": "done", "data": {"text": "已生成", "steps": 2}}],
            before=lambda: registry.execute("docx_create", {"filename": "通知"}),
        ),
    )

    resp = client.post(
        "/api/v1/agent/files/generate",
        headers=_headers(client),
        json={"question": "写一份实验室使用通知"},
    )
    assert resp.headers["content-type"].startswith("text/event-stream")

    events = _sse_events(resp.text)
    assert events[-1][0] == "done"
    assert events[-1][1]["file"]["original_name"] == "通知.docx"


def test_generate_route_returns_json_when_disabled(client, monkeypatch):
    monkeypatch.setenv("DOC_GEN_ENABLED", "0")
    body = client.post(
        "/api/v1/agent/files/generate",
        headers=_headers(client),
        json={"question": "写一份通知"},
    ).json()
    assert body["code"] == 1005


# ---------------------------------------------------------------- 会话归属


async def _edit_events(file_id: str, session_id: str | None = None) -> list[dict]:
    return [event async for event in service.edit(USER, file_id, "改一下", session_id=session_id)]


def test_generate_creates_session_when_missing(monkeypatch):
    """没传会话时后端补建一个，产出的文件带上 session_id。"""
    created = {}

    def before():
        _as(USER)
        created["file_id"] = _create("通知.docx")

    monkeypatch.setattr(
        service,
        "run_turn",
        _fake_run([{"event": "done", "data": {"text": "已生成", "steps": 1}}], before),
    )

    events = _run(_collect())
    done = [event for event in events if event["event"] == "done"][-1]

    assert done["data"]["file"]["session_id"].startswith("S-")
    row = store.get_owned(created["file_id"], USER["user_id"])
    assert row["session_id"] == done["data"]["file"]["session_id"]


def test_generate_keeps_given_session(monkeypatch):
    def before():
        _as(USER)
        _create("通知.docx")

    monkeypatch.setattr(
        service,
        "run_turn",
        _fake_run([{"event": "done", "data": {"text": "已生成", "steps": 1}}], before),
    )

    events = _run(
        _collect_with_session("S-FIXED-0001")
    )
    done = [event for event in events if event["event"] == "done"][-1]

    assert done["data"]["file"]["session_id"] == "S-FIXED-0001"


async def _collect_with_session(session_id: str, question: str = "写一份通知") -> list[dict]:
    return [event async for event in service.generate(USER, question, session_id=session_id)]


def test_edit_creates_session_when_missing(monkeypatch):
    """修改同样补建会话，改出来的文件能标明来自哪个对话。"""
    _as(USER)
    source_id = _create("原文.docx")
    monkeypatch.setattr(
        service,
        "run_turn",
        _fake_run(
            [
                {
                    "event": "tool_result",
                    "data": {"id": "1", "name": "docx_replace_text", "ok": True, "summary": "改好了"},
                },
                {"event": "done", "data": {"text": "已修改", "steps": 1}},
            ]
        ),
    )

    events = _run(_edit_events(source_id))
    done = [event for event in events if event["event"] == "done"][-1]

    assert done["data"]["file"]["session_id"].startswith("S-")
    row = store.get_owned(done["data"]["file"]["file_id"], USER["user_id"])
    assert row["session_id"] == done["data"]["file"]["session_id"]


def test_edit_sets_session_for_tools(monkeypatch):
    """改文档时要给工具层设好会话，否则工具产出的文件会丢来源。"""
    _as(USER)
    source_id = _create("原文.docx")
    seen = {}

    def before():
        seen["session"] = registry.current_session()

    monkeypatch.setattr(
        service,
        "run_turn",
        _fake_run([{"event": "done", "data": {"text": "好了", "steps": 1}}], before),
    )

    _run(_edit_events(source_id))

    assert seen["session"] and seen["session"].startswith("S-")


def test_upload_does_not_write_a_record(monkeypatch):
    """上传只挂会话，不单独占一轮——它和后面那句指令属于同一轮。"""
    from app.agent.documents import service as svc
    from app.agent.chat.models import AgentChatRecord
    from app.database import get_session

    from docx import Document

    buffer = io.BytesIO()
    Document().save(buffer)

    _as(USER)
    session_id = "S-UPLOAD-TEST"
    svc.upload(
        {"user_id": USER["user_id"], "username": USER["username"]},
        "通知.docx",
        buffer.getvalue(),
        session_id=session_id,
    )

    with get_session() as db:
        rows = db.query(AgentChatRecord).filter(AgentChatRecord.session_id == session_id).all()

    assert rows == []


# ---------------------------------------------------------------- 学生档案与扉页


@pytest.fixture(autouse=True)
def reset_profile():
    registry.set_profile(None)
    yield
    registry.set_profile(None)


def test_student_profile_is_seeded():
    """空库时会自动写入演示学生，能用学号查到档案。"""
    from app.auth import store as auth_store

    profile = auth_store.get_student_profile("222608854005")

    assert profile["name"] == "牛旭东"
    assert profile["grade"] == "2026级"
    assert profile["department"] == "计算机科学与技术学院"


def test_docx_create_adds_cover_with_profile():
    """生成 Word 时带扉页：姓名、学号、年级、学院都写在前面。"""
    from docx import Document

    registry.set_current_user("u-003")
    registry.set_profile(
        {
            "student_id": "222608854005",
            "name": "牛旭东",
            "grade": "2026级",
            "department": "计算机科学与技术学院",
        }
    )

    result = registry.execute("docx_create", {"filename": "通知.docx"})
    doc = Document(store.get_owned(result["file_id"], "u-003")["path"])
    texts = [p.text for p in doc.paragraphs if p.text.strip()]

    assert any("牛旭东" in t for t in texts)
    assert any("222608854005" in t for t in texts)
    assert any("2026级" in t for t in texts)


def test_student_can_login_with_school_id():
    from app.auth import service as auth_service

    user = auth_service.authenticate("222608854005", "123456")

    assert user is not None
    assert user["role"] == "student"


# ---------------------------------------------------------------- 模板开关


@pytest.fixture(autouse=True)
def reset_template():
    registry.set_template(True)
    yield
    registry.set_template(True)


def test_docx_without_template_has_no_cover():
    """关掉模板时出素稿，不加扉页。"""
    from docx import Document

    registry.set_current_user("u-003")
    registry.set_profile({"student_id": "222608854005", "name": "牛旭东", "grade": "2026级", "department": "计科院"})
    registry.set_template(False)

    result = registry.execute("docx_create", {"filename": "素稿.docx"})
    doc = Document(store.get_owned(result["file_id"], "u-003")["path"])
    texts = [p.text for p in doc.paragraphs if p.text.strip()]

    assert not any("牛旭东" in t for t in texts)


def test_docx_with_template_has_cover():
    """开着模板时照旧加扉页。"""
    from docx import Document

    registry.set_current_user("u-003")
    registry.set_profile({"student_id": "222608854005", "name": "牛旭东", "grade": "2026级", "department": "计科院"})
    registry.set_template(True)

    result = registry.execute("docx_create", {"filename": "带模板.docx"})
    doc = Document(store.get_owned(result["file_id"], "u-003")["path"])
    texts = [p.text for p in doc.paragraphs if p.text.strip()]

    assert any("牛旭东" in t for t in texts)


def test_pptx_gets_logo_on_every_slide(tmp_path):
    """导出后给每页左上角贴校徽：有图片就算成功。"""
    from pptx import Presentation

    from app.agent.documents import branding

    deck = tmp_path / "deck.pptx"
    prs = Presentation()
    for _ in range(2):
        prs.slides.add_slide(prs.slide_layouts[6])
    prs.save(str(deck))

    stamped = branding.stamp_logo_on_pptx(deck)

    if not branding.LOGO_PATH.is_file():
        assert stamped is False
        return

    assert stamped is True
    result = Presentation(str(deck))
    for slide in result.slides:
        assert any(shape.shape_type == 13 for shape in slide.shapes)  # 13 = PICTURE
