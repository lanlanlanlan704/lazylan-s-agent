# 图片的预处理与落盘：校验格式、去 EXIF、缩放、统一重编码为 JPEG。

import io
from pathlib import Path

from PIL import Image

from app.agent.config import vision_max_pixels
from app.agent.documents import store as file_store

# 允许的原始格式；服务端统一重编码成 JPEG，避免 SVG/GIF 等异常格式
ALLOWED_FORMATS = {"JPEG", "PNG", "WEBP"}
ALLOWED_EXT = {"jpg", "jpeg", "png", "webp"}


def preprocess(content: bytes) -> tuple[bytes, int, int]:
    """把原始图片重编码成 JPEG，返回 (字节, 宽, 高)。

    透明通道铺白底；重编码会一并去掉 EXIF，避免把拍摄地点等隐私带进模型。
    """
    try:
        with Image.open(io.BytesIO(content)) as img:
            image_format = (img.format or "").upper()
            if image_format not in ALLOWED_FORMATS:
                raise ValueError("只支持 JPG / PNG / WebP 图片")

            img.load()
            if img.mode in ("RGBA", "LA") or (
                img.mode == "P" and "transparency" in img.info
            ):
                rgba = img.convert("RGBA")
                background = Image.new("RGB", rgba.size, (255, 255, 255))
                background.paste(rgba, mask=rgba.split()[-1])
                rgb = background
            else:
                rgb = img.convert("RGB")

            limit = vision_max_pixels()
            rgb.thumbnail((limit, limit), Image.LANCZOS)

            output = io.BytesIO()
            rgb.save(output, format="JPEG", quality=85, optimize=True)
            return output.getvalue(), rgb.width, rgb.height
    except ValueError:
        raise
    except Exception as exc:  # Pillow 的各种解析异常统一成一句可读提示
        raise ValueError("图片无法解析，请换一张图片") from exc


def save_image(user_id: str, original_name: str, content: bytes) -> dict:
    """预处理后登记到 agent_files，返回含尺寸的文件信息。"""
    data, width, height = preprocess(content)

    stem = (original_name or "图片").rsplit(".", 1)[0] or "图片"
    saved = file_store.save_bytes(
        user_id=user_id,
        original_name=f"{stem}.jpg",
        ext="jpg",
        content=data,
        source="chat-image",
    )
    saved["width"] = width
    saved["height"] = height
    saved["media_type"] = "image/jpeg"
    return saved


def read_image(row: dict) -> bytes:
    """读取磁盘上的图片二进制。"""
    return Path(row["path"]).read_bytes()
