# 聊天模块的请求体模型。

from pydantic import BaseModel


class UiFeedbackItem(BaseModel):
    """上一轮界面动作的执行结果：前端只带失败项回来，供模型纠正说法。"""

    target: str = ""
    message: str = ""
    ok: bool | None = None


class ChatRequest(BaseModel):
    """一轮聊天：可选会话 + 问题 + 可选图片。

    界面能力（见 docs/办公Agent组/界面动作开发文档.md）：
    ui_context 是前端上报的"用户在看哪一页、选中了什么"，
    ui_feedback 是上一轮界面动作的失败回传。两者都可缺省；格式不对时忽略。
    原地替换（见 docs/办公Agent组/对话面板交互开发文档.md）：
    replace_record_id 指某一轮记录，后端删除该轮及之后的全部轮次后追加本轮。
    """

    session_id: str | None = None
    question: str = ""
    image_file_ids: list[str] | None = None
    replace_record_id: int | None = None
    ui_context: dict | None = None
    ui_feedback: list[UiFeedbackItem] | None = None


class SessionUpdateRequest(BaseModel):
    """会话更新：改标题和/或置顶，两个都不传视为参数错误。"""

    title: str | None = None
    pinned: bool | None = None


class StopRequest(BaseModel):
    """停止本轮回答：turn_id 取自流式接口的 start 事件。"""

    turn_id: int

