# 删除文件：DELETE /files/{file_id}（路由登记见 documents/router.py）

from fastapi import Depends

from app.agent.documents import service
from app.agent.documents.routes.deps import current_user, ok


def delete_file(file_id: str, user: dict = Depends(current_user)):
    """删除文件及其磁盘副本。"""
    # 删库记录和磁盘文件一起做，都在 service.delete_file 里
    service.delete_file(user, file_id)
    return ok()
