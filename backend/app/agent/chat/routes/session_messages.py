# 会话历史消息：GET /sessions/{session_id}/messages（路由登记见 chat/router.py）

from fastapi import Depends, Query

from app.agent.chat import store
from app.agent.chat.routes.deps import ok, owned_session
from app.agent.hitl import service as hitl_service


def session_messages(
    session_id: str = Depends(owned_session),
    limit: int = Query(20, ge=1, le=100),
    before_id: int | None = Query(None, ge=1),
):
    """某个会话的历史消息，按时间升序；before_id 用于上滑加载更早的记录。

    每条消息带 `pending_actions`：挂在这条回答上的审批卡片（含 action_id / 状态 /
    工具名 / 参数），刷新页面后据此恢复「确认执行 / 拒绝」按钮。
    每条消息还带 `widgets`：本轮产出的 Generative UI 卡片（`[{widget_id, type,
    title, data}]`，旧记录没有时为空数组），刷新后由前端组件重新渲染。
    """
    items, has_more = store.recent_records(session_id, limit, before_id)

    cards_map = hitl_service.cards_for_records([item["id"] for item in items])
    for item in items:
        item["pending_actions"] = [
            hitl_service.card_of(record) for record in cards_map.get(item["id"], [])
        ]

    return ok({"items": items, "has_more": has_more})

