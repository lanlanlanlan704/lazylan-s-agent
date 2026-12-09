# 路由层共用件：鉴权依赖、响应壳、SSE 拼装。
# 做法对齐 FastAPI 官方范式：鉴权用依赖、错误交给全局异常处理器。

import json

from fastapi import Request
from fastapi.responses import StreamingResponse

from app.agent.documents import service
from app.auth import security

# SSE 需要的两个响应头：禁缓存、禁代理缓冲
SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}


def current_user(request: Request) -> dict:
    """从请求里取当前登录用户。

    没登录时抛 DocumentError(1002)，由全局异常处理器统一翻译成
    {"code": 1002, ...}，接口里不用再自己判断。

    游客（role=visitor）不能用文档功能：我的文件、上传、生成、修改、下载一律
    拒绝，抛 1003。游客是校外人员，文档能力只对校内账号开放。
    """
    user = security.get_current_user(request)
    if user is None:
        raise service.DocumentError(1002, "未登录或登录已过期")
    if user.get("role") == "visitor":
        raise service.DocumentError(1003, "游客不能使用文档功能，请使用校内账号登录")
    return user


def ok(data=None) -> dict:
    """成功响应壳。"""
    return {"code": 0, "message": "ok", "data": data}


def sse(event: str, data: dict) -> str:
    """拼一条 SSE 消息：event 名 + JSON 数据 + 两个换行（分隔符）。"""
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


async def sse_response(stream, error_message: str) -> StreamingResponse:
    """把能力层产出的事件流转成 SSE 响应。

    先手动取第一条，让"文件不存在""功能未开启"这类错误在建立流之前抛出来，
    这样还能返回正常的 JSON 错误；取到的那条要补发，否则会丢第一条。
    """
    try:
        first = await stream.__anext__()
    except StopAsyncIteration:
        first = None

    async def event_generator():
        try:
            if first is not None:
                yield sse(first["event"], first["data"])
            async for event in stream:
                yield sse(event["event"], event["data"])
        except Exception:
            # 流已经开始，HTTP 200 早发出去了，只能用 error 事件收尾
            yield sse("error", {"message": error_message})

    return StreamingResponse(
        event_generator(), media_type="text/event-stream", headers=SSE_HEADERS
    )
