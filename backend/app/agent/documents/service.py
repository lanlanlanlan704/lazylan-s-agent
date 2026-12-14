# 文档修改的能力层：上传校验、文件管理、一轮修改的编排。
# 不依赖 FastAPI；路由只解析参数、校验登录、包装响应。

import io
import logging
from typing import AsyncIterator

from app.agent import config, knowledge
from app.agent.config import (
    doc_edit_enabled,
    doc_gen_enabled,
    doc_keep_files,
    doc_max_upload_mb,
)
from app.agent.documents import registry, store
from app.auth import store as auth_store
from app.agent.documents.loop import READ_ONLY_TOOLS, run_turn

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = (
    f"你是{config.school_name()}智慧校园的办公助手，现在负责帮用户修改一份已有的文档。\n"
    "工作方式：\n"
    "1. 先调用 read_document（或 pdf_read_text）看清文档结构，不要凭空猜段落编号；\n"
    "2. 再用提供的工具逐处修改，一次可以改多处；\n"
    "3. 工具返回 ok 为 false 说明这一步没成功，根据错误信息调整参数后再试，"
    "不要重复同样的调用；\n"
    "4. 修改完成后用一两句话说明改了什么，不要输出 Markdown，不要罗列工具名。\n"
    "改演示文稿走另一条路：先用 pptx_edit_open 打开（保住原版式，不重画），"
    "读 workflows/edit-native-pptx.md 了解编辑规范，用 pptx_edit_summary 看页面清单，"
    "只改需要改的那几页（pptx_edit_read_page 读、pptx_edit_write_page 写回），"
    "最后 pptx_edit_check 质检、pptx_edit_export 导出；不要用生成流程把整份 deck 重画。\n"
    "用户要把文件转成 PDF 时用 convert_to_pdf：Word / Excel / 图片都可以，"
    "多张图片会按顺序合成一份；PPT 目前不支持转换，如实说明即可。\n"
    "限制：Word 只能改文字和表格单元格的值，不能改字体、字号、颜色、版式；"
    "PDF 无法原位修改；"
    "不要向用户提 ppt-master 这类只有服务器命令行才能用的工具，用户那边用不了，直接帮他做完即可。\n"
    "如果用户的要求无法通过现有工具完成，直接说明原因，不要假装已经改好。"
)


GENERATE_SYSTEM_PROMPT = (
    f"你是{config.school_name()}智慧校园的办公助手，现在负责按用户需求新建一份文档。\n"
    "第一步先判断用户要哪种格式，三种流程互不相同，不要混用：\n"
    "- 用户说 PPT、演示文稿、幻灯片、汇报/宣讲材料 → 走「演示文稿流程」；\n"
    "- 用户要表格、台账、清单、数据统计 → 用 xlsx_create + xlsx_write_block；\n"
    "- 其余（通知、报告、说明、方案、纪要等）→ 用 docx_create + docx_add_sections。\n"
    "「演示文稿流程」：\n"
    "1. 用 pptx_skill_doc 传空 name 看有哪些文档，再读 scripts/docs/svg-contract.md "
    "与 scripts/docs/svg-pipeline.md 了解页面规范；\n"
    "2. 用 pptx_write_pages 一次写完所有页面，每页给 {filename, content}，"
    "统一放在同一个目录（如 svg_output/P01.svg、P02.svg）；\n"
    "3. 最后**调用一次 pptx_render**（directory 传那个目录）收尾，它内部完成质检、转换与导出。"
    "不要自己调 svg-to-pptx，也不要用 python-pptx 拼版。\n"
    "通用要求：\n"
    "- 提供了知识库内容时，学校具体事实（楼名、房间号、宿舍楼层、门禁、设施等）优先依据知识库，"
    "不要编造；知识库没有的写“待填”或说明信息不足；\n"
    "- 内容一次成型，不留占位符，不写“（此处补充）”这类空位；\n"
    "- 不知道该填的日期、联系人、房间号时写“待填”，不要编造学校的具体事实；\n"
    "- 工具返回 ok 为 false 时按错误信息调整参数，不要重复同样的调用，也不要反复跑 --help；\n"
    "- 完成后用一两句话说明产出了什么，不要输出 Markdown，不要罗列工具名；\n"
    "- 只能生成文字与表格，不能生成图片、图表或 PDF；不要改动已有的其它文件。"
)

# 生成模式只暴露创建类工具，避免模型去读改一个不相干的已有文件。
# 只保留批量写入工具：单条版本（docx_add_section）留给修改模式，
# 生成时给出单条会诱导模型一节一次地往返，白白消耗步数。
GENERATE_TOOL_NAMES = [
    "docx_create",
    "docx_add_sections",
    "docx_add_table",
    "xlsx_create",
    "xlsx_write_block",
    # 演示文稿走 ppt-master 的 CLI，不在后端自己拼版
    "pptx_skill_doc",
    "pptx_skill_run",
    "pptx_write_file",
    "pptx_write_pages",
    "pptx_render",
]

# 生成时用户选定的格式 → 追加给模型的一句约束
OUTPUT_TYPE_HINTS = {
    "docx": "本轮只在 Word（.docx）里出稿，用 docx_create + docx_add_sections，不要改用其它格式。",
    "xlsx": "本轮只在 Excel（.xlsx）里出稿，用 xlsx_create + xlsx_write_block，不要改用其它格式。",
    "pptx": "本轮只在演示文稿（.pptx）里出稿，走 ppt-master 的页面流程，不要改用其它格式。",
}


def _edit_tool_names() -> list[str]:
    """修改模式的工具清单：注册表里的全部工具，排除生成专用的创建类。

    pptx_skill_doc 虽然算生成类，但改 PPT 前也要读技能文档，单独补回来。
    """
    # 返回了工具清单中所有不是在生成工具和pptx_skill_doc的函数名
    return [
        name
        for name in registry.TOOLS
        if name not in GENERATE_TOOL_NAMES or name == "pptx_skill_doc"
    ]


class DocumentError(Exception):
    """带错误码的业务异常，由路由层翻译成统一响应壳。"""

    def __init__(self, code: int, message: str):
        super().__init__(message)  # super() 是呼叫老爸Exception
        self.code = code
        self.message = message


def _check_enabled() -> None:
    """修改功能的总开关；关掉时抛 1005，由路由层翻译成响应壳。"""
    if not doc_edit_enabled():
        raise DocumentError(1005, "文档修改功能未开启")


def _check_gen_enabled() -> None:
    """生成功能的总开关；和修改分开控制，便于只关其中一边。"""
    if not doc_gen_enabled():
        raise DocumentError(1005, "文档生成功能未开启")


def _ext_of(name: str) -> str:
    """取小写扩展名（不含点）；没有后缀时返回空串。"""

    # 从右切，只切一刀
    return name.rsplit(".", 1)[-1].lower() if "." in name else ""


def _validate_openable(ext: str, content: bytes) -> None:
    """用对应的库真的打开一次，坏文件在这里就挡掉。"""
    buffer = io.BytesIO(content)
    try:
        if ext == "docx":
            from docx import Document

            Document(buffer)
        elif ext == "xlsx":
            from openpyxl import load_workbook

            load_workbook(buffer)
        elif ext == "pptx":
            from pptx import Presentation

            Presentation(buffer)
        elif ext == "pdf":
            from pypdf import PdfReader

            reader = PdfReader(buffer)
            if reader.is_encrypted:
                raise DocumentError(1006, "PDF 已加密，无法读取")
        elif ext in ("jpg", "jpeg", "png", "webp"):
            # 图片靠 Pillow 能不能打开判断，截断的文件会在这里失败
            from PIL import Image

            Image.open(buffer).verify()
    except DocumentError:
        raise
    except Exception:
        raise DocumentError(1006, "文件无法解析，可能已损坏")


def upload(user: dict, filename: str, content: bytes, session_id: str | None = None) -> dict:
    """校验并保存用户上传的文档。

    校验顺序：扩展名白名单 → 非空 → 大小上限 → 用对应库真打开一次。
    任何一步不过都抛 DocumentError，不会留下半截文件。
    """
    _check_enabled()

    # 文件名是判断格式的唯一依据（不做内容嗅探），所以缺名字或缺后缀都直接提醒重传
    name = (filename or "").strip()
    if not name:
        raise DocumentError(1005, "没有拿到文件名，请重新选择文件后再上传")

    ext = _ext_of(name)
    if not ext:
        raise DocumentError(1005, "文件缺少扩展名，无法判断格式；请确认选中的是完整文件")
    if ext not in store.EXT_MEDIA:
        raise DocumentError(1005, f"只支持 {', '.join(store.EXT_MEDIA)} 格式")

    if not content:
        raise DocumentError(1005, "文件内容为空")

    limit = doc_max_upload_mb() * 1024 * 1024
    if len(content) > limit:
        raise DocumentError(1005, f"文件超过 {doc_max_upload_mb()}MB 上限")

    # 扩展名能改，能不能真的解析才作数
    _validate_openable(ext, content)

    # 和聊天一致：上传也算一次"会话内的动作"，没有会话就补建一个
    session_id = _resolve_session(user, session_id, f"上传：{name}")
    # 上传只关联会话，不单独写一轮记录——它通常和后面那句指令属于同一轮
    return store.save_bytes(
        user["user_id"], name, ext, content, source="upload", session_id=session_id
    )


def list_files(user: dict, limit: int) -> dict:
    """当前用户的文件列表；has_more 表示还有更早的没返回。

    列表是用户唯一能看到文件的地方，所以保留策略也在这里执行：
    先按 DOC_KEEP_FILES 清掉更早的文件，再返回最近的一批。
    """
    store.prune_files(user["user_id"], doc_keep_files())
    items, has_more = store.list_files(user["user_id"], limit)
    return {"items": items, "has_more": has_more}


def get_file(user: dict, file_id: str) -> dict:
    """取文件信息（含真实路径），用于下载。"""
    row = store.get_owned(file_id, user["user_id"])
    if row is None:
        raise DocumentError(1004, "文件不存在")
    return row


def delete_file(user: dict, file_id: str) -> None:
    """删除文件（库记录 + 磁盘文件）；不属于当前用户时按"不存在"处理。"""
    if not store.delete_file(file_id, user["user_id"]):
        raise DocumentError(1004, "文件不存在")


# source 是原文件的数据库记录，working_id：工作副本的 file_id
def _build_messages(source: dict, working_id: str, question: str) -> list[dict]:  # 拼接给模型发送的提示词
    """拼这一轮的两条消息：修改模式的系统提示 + 带文件信息的用户要求。

    file_id 传的是**工作副本**的 id，模型拿这个 id 调工具就不会碰到原文件。
    """
    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {
            "role": "user",
            "content": (
                f"要修改的文件：{source['original_name']}（file_id={working_id}，"
                f"类型 .{source['ext']}）\n"
                f"用户要求：{question}"
            ),
        },
    ]


def _resolve_session(user: dict, session_id: str | None, title: str) -> str:
    """没有会话时新建一个，让产出的文件能标明"来自哪个对话"。

    前端只在发过聊天消息后才有会话 id；用户直接点文件卡片修改、
    或点「生成文档」时还拿不到，这里就地补一个。
    """
    if session_id:
        return session_id

    from app.agent.chat import store as chat_store

    return chat_store.create_session(user["user_id"], (title or "文档处理")[:20])


def _record_action(user: dict, session_id: str, question: str, answer: str) -> None:
    """把这次文件操作写进会话，切回该会话时能看到一条记录。

    上传 / 修改 / 生成都不走聊天接口，本来不会留下任何消息；
    不写的话新建的会话就是空壳，点进去一片空白。
    """
    from app.agent.chat import store as chat_store

    try:
        record_id = chat_store.save_record(user, session_id, question, f"[user]{question}")
        chat_store.set_output(record_id, answer)
    except Exception:
        # 记录失败不该影响文件操作本身
        logger.exception("record file action failed session=%s", session_id)


async def edit(
    user: dict, file_id: str, question: str, session_id: str | None = None
) -> AsyncIterator[dict]:
    """执行一次修改：读原文件 → 建副本 → agent 循环 → 保留或丢弃副本。

    产出的事件与前端 SSE 协议一致：token / tool_call / tool_result / done / error。
    """
    _check_enabled()

    source = store.get_owned(file_id, user["user_id"])
    if source is None:
        raise DocumentError(1004, "文件不存在")

    # 没有会话时补一个，产出的文件才能显示"来自哪个对话"
    session_id = _resolve_session(user, session_id, f"修改：{source['original_name']}")

    # 先复制出一份工作副本，后面所有写操作都落在副本上
    working = store.copy_as_working(file_id, user["user_id"], session_id=session_id)
    working_id = working["file_id"]

    registry.set_current_user(user["user_id"])
    registry.set_current_username(user.get("username", ""))
    registry.set_current_role(user.get("role", ""))
    # 工具建文件时会取 current_session()，不设的话产物就丢了来源
    registry.set_session(session_id)
    registry.begin_turn()
    # 模型即使拿着原文件 ID 调用工具，也一律落到副本上
    registry.set_file_alias({file_id: working_id})
    messages = _build_messages(source, working_id, question)

    mutated = False    # 是由已经动过文件
    finished = False   # 是否已经完成全部修改

    try:
        # run_turn造出五种情况
        async for event in run_turn(messages, registry.openai_tools(_edit_tool_names())):  # 这里给了编辑工具名，如果没给则是默认全部工具，具体中键点击详见函数
            # 只读工具（读文档、列文件）成功不算改动，避免产生"内容一样的副本"
            # 这段代码的主要作用就是为了判断文件是否有被更改（这是第四种情况tool_result）
            if event["event"] == "tool_result":
                data = event["data"]
                if data["ok"] and data["name"] not in READ_ONLY_TOOLS:
                    mutated = True

            # 这是第五种情况-done
            if event["event"] == "done":
                finished = True
                final = store.get_owned(working_id, user["user_id"])
                if mutated and final is not None:
                    # 工具改写的是磁盘文件，库里的 size 停在复制那一刻，收尾时校正一次
                    size = store.refresh_size(working_id, user["user_id"])
                    yield {
                        "event": "done",
                        "data": {
                            "file": {
                                "file_id": final["file_id"],
                                "original_name": final["original_name"],
                                "ext": final["ext"],
                                "size": size if size is not None else final["size"],
                                "source": final["source"],
                                "parent_file_id": final["parent_file_id"],
                                "session_id": session_id,
                                "created_at": final["created_at"],
                            },
                            "summary": event["data"]["text"],
                        },
                    }
                else:
                    store.discard(working_id, user["user_id"])
                    yield {
                        "event": "done",
                        "data": {"file": None, "summary": event["data"]["text"]},
                    }
                # 把这次修改写进会话，切回该会话时能看到
                _record_action(user, session_id, question, event["data"]["text"] or "")
                continue

            #  剩下三种情况模型不需要处理，直接返回给前端就行 1.token 事件（大模型正在说话） 2.tool_call 事件（大模型要开始用工具了）
            # 3.error 事件（AI 服务报错崩溃）
            yield event

    except Exception:
        logger.exception("edit failed file=%s", file_id)
        store.discard(working_id, user["user_id"])
        yield {"event": "error", "data": {"message": "修改失败，请稍后重试"}}
        return

    if not finished:
        # 循环异常结束（例如步数超限），副本里可能有半成品，一律丢弃
        store.discard(working_id, user["user_id"])


def _knowledge_context(
    question: str,
    role: str | None,
    department_id: str | None = None,
    grade: str | None = None,
) -> str:
    """给生成/修改用的知识库上下文；检索失败时返回空串，不影响文档生成。"""
    try:
        from app.agent.knowledge import versions

        docs = knowledge.search(
            question,
            role=role,
            department_id=department_id,
            user_grade=versions.normalize_grade(grade or "") if grade else None,
        )
    except Exception:
        logger.exception("knowledge search failed question=%s", question)
        return ""
    from app.agent.knowledge import versions

    def entry(doc: dict) -> str:
        header = versions.context_header(doc) if doc.get("doc_group_id") else ""
        body = f"【{doc['title']}】{doc['content']}"
        return f"{header}\n{body}" if header else body

    return "\n\n".join(entry(doc) for doc in docs)


async def generate(
    user: dict,
    question: str,
    session_id: str | None = None,
    output_type: str = "",
    use_template: bool = True,
) -> AsyncIterator[dict]:
    """按一句需求直接产出一份新文档。

    产出的事件与前端 SSE 协议一致：token / tool_call / tool_result / done / error。
    done.file 是本轮产出的文件；模型只说话、没有建文件时为 None。
    """
    _check_gen_enabled()

    registry.set_current_user(user["user_id"])
    registry.set_current_username(user.get("username", ""))
    registry.set_current_role(user.get("role", ""))
    # 是否套用学校模板（扉页 / 每页校徽），由前端开关决定
    registry.set_template(use_template)
    # 学生账号：把档案带进上下文，生成 Word 时用它写扉页
    student_profile = auth_store.get_student_profile(user.get("username", ""))
    registry.set_profile(student_profile)
    # 没有会话时补一个，产出的文件才能显示"来自哪个对话"
    session_id = _resolve_session(user, session_id, f"生成：{question}")
    registry.set_session(session_id)
    # 生成模式不涉及已有文件，清空重定向表，避免沿用上一轮的别名
    registry.set_file_alias({})
    registry.begin_turn()

    system_prompt = GENERATE_SYSTEM_PROMPT
    if output_type in OUTPUT_TYPE_HINTS:
        # 用户在界面上选定了格式，这一轮就只出这一种
        system_prompt = f"{system_prompt}\n{OUTPUT_TYPE_HINTS[output_type]}"

    if output_type == "pptx" and use_template:
        # 校徽由后端在导出后贴图，这里只要求模型把左上角让出来
        system_prompt = (
            f"{system_prompt}\n版式要求：每一页的左上角要预留一块约 1.5 英寸 × 1.0 英寸的空白区域"
            f"（约 144×96 像素），不要在那里放标题、图形或文字——系统会在该位置叠加校徽。"
        )

    messages = [{"role": "system", "content": system_prompt}]
    from app.auth import departments

    profile = student_profile or {}
    knowledge_text = _knowledge_context(
        question,
        user.get("role"),
        departments.department_id_for_user(user),
        profile.get("grade"),
    )
    if knowledge_text:
        # 学校具体事实优先来自知识库，避免生成时编造房间号、宿舍楼层等
        messages.append({"role": "system", "content": f"知识库内容：\n{knowledge_text}"})
    messages.append({"role": "user", "content": f"用户需求：{question}"})

    finished = False

    try:
        async for event in run_turn(messages, registry.openai_tools(GENERATE_TOOL_NAMES)):
            if event["event"] != "done":
                yield event
                continue

            finished = True
            # 获取一下模型最后说的话，目的是兜底，万一前端没把流式 token 拼成完整文字，还能从 done 里拿到一份完整的。
            summary_text = event["data"].get("text", "")
            # 把这次生成写进会话，切回该会话时能看到
            _record_action(user, session_id, question, summary_text)
            # 本轮模型建的文件按创建顺序记在 registry 里，第一个当主产物
            primary = _first_created(user)
            if primary is None:
                yield {"event": "done", "data": {"file": None, "summary": summary_text}}
                continue

            # 模型可能建了多个文件，只保留第一个为产物，其余清掉
            _discard_created_except(user["user_id"], primary["file_id"])
            yield {
                "event": "done",
                "data": {"file": _file_payload(primary, user), "summary": summary_text},
            }
    except Exception:
        logger.exception("generate failed user=%s", user["user_id"])
        _discard_created(user["user_id"])
        yield {"event": "error", "data": {"message": "生成失败，请稍后重试"}}
        return

    if not finished:
        # 模型调用失败（已推送 error），把可能建了一半的文件清掉
        _discard_created(user["user_id"])


def _first_created(user: dict) -> dict | None:
    """本轮新建的第一个文件；一个都没有时返回 None。"""
    for file_id in registry.created_files():
        row = store.get_owned(file_id, user["user_id"])
        if row is not None:
            return row
    return None


def _file_payload(row: dict, user: dict) -> dict:
    """整理成 done.file 的字段，并按磁盘实际大小校正 size。"""
    size = store.refresh_size(row["file_id"], user["user_id"])
    return {
        "file_id": row["file_id"],
        "original_name": row["original_name"],
        "ext": row["ext"],
        "size": size if size is not None else row["size"],
        "source": row["source"],
        "parent_file_id": row["parent_file_id"],
        "session_id": row.get("session_id"),
        "created_at": row["created_at"],
    }


def _discard_created(user_id: str) -> None:
    """清掉本轮新建的文件（记录 + 磁盘），用于失败收尾。"""
    for file_id in registry.created_files():
        store.discard(file_id, user_id)


def _discard_created_except(user_id: str, keep_file_id: str) -> None:
    """保留一个产物，其余本轮新建的文件一并清掉。"""
    for file_id in registry.created_files():
        if file_id != keep_file_id:
            store.discard(file_id, user_id)
