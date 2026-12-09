# 图像能力层：上传校验、取图、构造多模态消息、调用视觉模型。
# 不依赖 FastAPI；路由层只做参数与登录校验。

import base64

from app.agent import config
from app.agent.documents import store as file_store
from app.agent.vision import providers, storage


class VisionError(Exception):
    """带错误码的业务异常，由路由层的全局处理器翻译成响应壳。"""

    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def _ensure_enabled() -> None:
    if not config.vision_enabled():
        raise VisionError(1005, "图片理解功能未开启")


def upload(user: dict, filename: str, content: bytes) -> dict:
    """校验并保存一张图片，返回 file_id、尺寸与大小。"""
    _ensure_enabled()

    if not content:
        raise VisionError(1001, "文件为空")

    limit = config.vision_max_mb() * 1024 * 1024
    if len(content) > limit:
        raise VisionError(1005, f"图片不能超过 {config.vision_max_mb()} MB")

    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if ext not in storage.ALLOWED_EXT:
        raise VisionError(1005, "只支持 JPG / PNG / WebP 图片")

    try:
        saved = storage.save_image(user["user_id"], filename, content)
    except ValueError as exc:
        raise VisionError(1005, str(exc)) from exc

    return {
        "file_id": saved["file_id"],
        "name": saved["original_name"],
        "size": saved["size"],
        "width": saved["width"],
        "height": saved["height"],
        "media_type": saved["media_type"],
    }


def load_for_turn(user: dict, file_ids: list[str]) -> list[dict]:
    """取本轮要送进模型的图片，转成 data URL；校验归属与数量。"""
    if not file_ids:
        return []

    _ensure_enabled()

    if len(file_ids) > config.vision_max_images():
        raise VisionError(1001, f"单轮最多 {config.vision_max_images()} 张图片")

    if not providers.is_configured():
        raise VisionError(4001, "未配置视觉模型，请在 .env 中设置 LLM_* 或 VISION_*")

    images: list[dict] = []
    for file_id in file_ids:
        row = file_store.get_owned(file_id, user["user_id"])
        if row is None:
            raise VisionError(1003, "无权访问该图片")
        if row["ext"] not in storage.ALLOWED_EXT:
            raise VisionError(1005, "只支持 JPG / PNG / WebP 图片")

        media_type = row.get("media_type") or "image/jpeg"
        encoded = base64.b64encode(storage.read_image(row)).decode("ascii")
        images.append(
            {
                "file_id": file_id,
                "name": row["original_name"],
                "size": row["size"],
                "media_type": media_type,
                "data_url": f"data:{media_type};base64,{encoded}",
            }
        )
    return images


def build_content(question: str, images: list[dict]) -> list[dict]:
    """把问题和图片拼成 OpenAI 兼容的多模态 content 数组。"""
    content: list[dict] = [{"type": "text", "text": question}]
    for image in images:
        content.append(
            {
                "type": "image_url",
                "image_url": {
                    "url": image["data_url"],
                    "detail": config.vision_detail(),
                },
            }
        )
    return content


def attachments_meta(images: list[dict]) -> list[dict]:
    """给前端/历史用的附件元数据，不带 base64。"""
    return [
        {"file_id": image["file_id"], "name": image["name"], "size": image["size"]}
        for image in images
    ]


async def stream_answer(messages: list[dict]):
    """流式调用视觉模型。"""
    async for piece in providers.stream_chat_completion(messages):
        yield piece
