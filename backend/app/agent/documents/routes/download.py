# 下载文件本体：GET /files/{file_id}/download（路由登记见 documents/router.py）

from urllib.parse import quote

from fastapi import Depends
from fastapi.responses import FileResponse

from app.agent.documents import service
from app.agent.documents.routes.deps import current_user


def download_file(file_id: str, user: dict = Depends(current_user)):
    """下载文件本体，文件名按 RFC 5987 编码，中文不乱码。"""
    # get_file 负责"这个文件是不是这个用户的"，越权会抛 DocumentError
    row = service.get_file(user, file_id)

    # HTTP 头只允许 ASCII，中文文件名先 percent-encode，
    # 再用 filename*=UTF-8'' 告诉浏览器按 UTF-8 解码
    filename = quote(row["original_name"])
    return FileResponse(
        row["path"],
        media_type="application/octet-stream",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{filename}"},
    )
