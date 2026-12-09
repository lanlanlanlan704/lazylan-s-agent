# 文档的存储层：落盘、登记、归属校验、版本复制。
# 路径完全由 file_id 生成，外部传入的文件名只作为展示用的 original_name。

import io
import secrets
import time
from pathlib import Path

from app.agent.config import doc_workspace_dir
from app.agent.chat.models import AgentSession
from app.agent.documents.models import AgentFile
from app.database import get_session


# 文件后缀 -> MIME 类型映射字典，只覆盖 Office OpenXML + PDF
EXT_MEDIA = {
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "pdf": "application/pdf",
    # 图片：主要用于"转 PDF"
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "png": "image/png",
    "webp": "image/webp",
}


class FileOutsideWorkspace(Exception):
    """解析出的路径跑出了工作区根目录。"""

# 生成文件 ID
_schema_checked: set[str] = set()


# 检查一下agent_files这个表上面是不是有session_id这个列
def _ensure_schema() -> None:
    """老库缺 session_id 列时补上。

    项目没有迁移工具（没接 Alembic），而建表语句只对新建库生效，
    所以这里做一次幂等补列，避免队友拉下代码后旧库报缺列。
    """
    from app.database import database_url, get_engine

    url = database_url()
    if url in _schema_checked:
        return
    _schema_checked.add(url)

    if not url.startswith("sqlite"):
        return  # 只有本地 SQLite 需要补列；其它库靠正式迁移

    with get_engine().connect() as conn:
        columns = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(agent_files)")}
        if columns and "session_id" not in columns:
            conn.exec_driver_sql("ALTER TABLE agent_files ADD COLUMN session_id TEXT")
            conn.commit()


def new_file_id() -> str:
    return f"F-{time.strftime('%Y%m%d')}-{secrets.token_hex(4).upper()}"


# 创建文档存储的工作区文件夹并返回存储的地址
def workspace_root() -> Path:
    root = doc_workspace_dir()  #doc_workspace_dir() 是存储文档的位置
    root.mkdir(parents=True, exist_ok=True)
    return root


# 在上面创建的工作区文件夹下面再创建每个用户自己的文件夹用来存储自己的文件并返回路径
def _user_dir(user_id: str) -> Path:
    path = workspace_root() / _safe_segment(user_id)
    path.mkdir(parents=True, exist_ok=True)
    return path

# 把用户名字转成可以安全拼接进文件路径的片段
def _safe_segment(value: str) -> str:
    """用户名/文件名里可能带路径分隔符，统一转义成下划线。"""
    # str.isalnum()：判断字符是不是字母 (a-z,A-Z) 或者 数字 (0-9) 返回true证明是
    cleaned = "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in value)
    return cleaned or "user"


# 返回文档在项目当中存储的绝对路径
def _absolute(row: AgentFile) -> Path:
    root = workspace_root().resolve()
    # 数据表里面存储的是相对路径，方便迁移代码，不把路径写死
    candidate = (root / row.stored_path).resolve()
    if candidate != root and root not in candidate.parents:
        raise FileOutsideWorkspace(row.stored_path)
    return candidate


# 把orm对象转换成json返回
def _to_dict(row: AgentFile) -> dict:
    return {
        "file_id": row.file_id,
        "original_name": row.original_name,
        "ext": row.ext,
        "size": row.size,
        "source": row.source,
        "parent_file_id": row.parent_file_id,
        "session_id": row.session_id,
        "created_at": row.created_at,
    }


# 创建文件并把文件记录入库
def save_bytes(
    user_id: str,
    original_name: str,
    ext: str,
    content: bytes,    # content是完整的文件二进制内容
    source: str = "upload",
    parent_file_id: str | None = None,
    session_id: str | None = None,
) -> dict:
    """写盘并登记一条文件记录，返回文件信息。"""
    _ensure_schema()
    file_id = new_file_id()
    stored_path = f"{_safe_segment(user_id)}/{file_id}.{ext}"
    target = _user_dir(user_id) / f"{file_id}.{ext}"
    target.write_bytes(content) # 文件不存在直接创建并往里面写，存在就覆盖掉重写（mode='wb'）

    now = time.time()
    with get_session() as db:
        db.add(
            AgentFile(
                file_id=file_id,
                user_id=user_id,
                original_name=original_name,
                ext=ext,
                media_type=EXT_MEDIA.get(ext, "application/octet-stream"),
                size=len(content),
                stored_path=stored_path,
                source=source,
                parent_file_id=parent_file_id,
                session_id=session_id,
                created_at=now,
            )
        )
        db.commit()

    return {
        "file_id": file_id,
        "original_name": original_name,
        "ext": ext,
        "size": len(content),
        "source": source,
        "parent_file_id": parent_file_id,
        "session_id": session_id,
        "created_at": now,
    }


def get_owned(file_id: str, user_id: str) -> dict | None:
    """取属于该用户的文件信息（含真实路径）；不是本人的一律当作不存在。"""
    _ensure_schema()
    with get_session() as db:
        row = db.get(AgentFile, file_id)  # row是数据库里的一行记录
        if row is None or row.user_id != user_id:
            return None
        data = _to_dict(row)
        data["path"] = str(_absolute(row))
        return data

# 获取具体用户的文件列表
def list_files(user_id: str, limit: int) -> tuple[list[dict], bool]:
    _ensure_schema()
    with get_session() as db:
        rows = (
            db.query(AgentFile)
            .filter(AgentFile.user_id == user_id)
            .order_by(AgentFile.created_at.desc())
            .limit(limit + 1)    # 多查一个来判断后面还有没有数据
            .all()
        )
    has_more = len(rows) > limit
    rows = rows[:limit]

    titles: dict[str, str] = {}
    session_ids = [row.session_id for row in rows if row.session_id]
    if session_ids:
        with get_session() as db:
            titles = dict(
                db.query(AgentSession.session_id, AgentSession.title)
                .filter(AgentSession.session_id.in_(session_ids))
                .all()
            )

    items = []
    for row in rows:
        data = _to_dict(row)
        # 转化成字典后，查询的是id，放进去的是标题
        data["session_title"] = titles.get(row.session_id) if row.session_id else None
        items.append(data)
    return items, has_more

# 防止文件更改后仍然沿用上传时的大小，将更改后的文件重新从磁盘加载一遍
def refresh_size(file_id: str, user_id: str) -> int | None:
    """按磁盘实际大小回写 size；文件缺失或无权访问返回 None。"""
    with get_session() as db:
        row = db.get(AgentFile, file_id)
        if row is None or row.user_id != user_id:
            return None

        path = _absolute(row)
        if not path.exists():
            return None

        size = path.stat().st_size
        if row.size != size:
            row.size = size
            db.commit()
        return size


def delete_file(file_id: str, user_id: str) -> bool:
    """删除记录与磁盘文件；不属于该用户返回 False。"""
    with get_session() as db:
        row = db.get(AgentFile, file_id)
        if row is None or row.user_id != user_id:
            return False
        path = _absolute(row)
        db.delete(row)
        db.commit()
    path.unlink(missing_ok=True)
    return True


def prune_files(user_id: str, keep: int) -> list[str]:
    """删掉该用户第 keep 个之后（更早）的文件，返回被删的 file_id 列表。

    排序口径与 list_files 一致（created_at 倒序），所以留下来的正好是面板里能看到的那批。
    记录和磁盘文件一起清理；越出工作区的记录只删行，不动磁盘。
    """
    with get_session() as db:
        rows = (
            db.query(AgentFile)
            .filter(AgentFile.user_id == user_id)
            .order_by(AgentFile.created_at.desc())
            .offset(keep)   # 跳过要保留的那 keep 个
            .all()
        )
        if not rows:
            return []

        deleted: list[tuple[str, Path | None]] = []
        for row in rows:
            try:
                path = _absolute(row)
            except FileOutsideWorkspace:
                path = None
            # commit 之后 ORM 对象会过期，先把要用的字段取出来
            deleted.append((row.file_id, path))
            db.delete(row)
        db.commit()

    for _, path in deleted:
        if path is not None:
            path.unlink(missing_ok=True)

    return [file_id for file_id, _ in deleted]


# 修改文档时首先复制出一个副本，然后修改副本，保证原文件不会被破坏
def copy_as_working(file_id: str, user_id: str, session_id: str | None = None) -> dict:
    """把原文件复制成一份工作副本（已登记），返回副本信息。"""
    source = get_owned(file_id, user_id)
    if source is None:
        raise FileNotFoundError(file_id)

    src_path = Path(source["path"])
    content = src_path.read_bytes()  # content是文件中的全部字节
    return save_bytes(    # 新文件创建和记录入库
        user_id=user_id,
        original_name=_derived_name(source["original_name"], source["ext"]),
        ext=source["ext"],
        content=content,
        source="derived",
        parent_file_id=file_id,
        session_id=session_id,
    )

# 给根据原文档改出来的文档一个名字
def _derived_name(original_name: str, ext: str) -> str:
    if original_name.lower().endswith(f".{ext}"):
        stem = original_name[: -(len(ext) + 1)]
    else:
        stem = original_name
    return f"{stem}（已修改）.{ext}"


# 当工作副本（工作文档）处理失败、发生异常时，调用它把这份没用的工作副本从数据库和磁盘里删掉，避免留下垃圾文件。
def discard(file_id: str, user_id: str) -> None:
    """失败收尾：删掉工作副本，不留垃圾。"""
    delete_file(file_id, user_id)


# 第二期（生成）：按格式造一个空文档并登记，作为生成的起点
def create_blank(
    user_id: str,
    filename: str,
    ext: str,
    sheets: list[str] | None = None,  # 创建的文件所有的sheet
    session_id: str | None = None,
) -> dict:
    """按格式造一个空文档并登记（source=generated），返回文件信息。

    filename 只作为展示名，磁盘路径仍由 file_id 生成；xlsx 用 sheets 指定工作表名。
    PPT 不走这里——演示文稿的生成与修改由 ppt-master 技能承担。
    """
    if ext not in ("docx", "xlsx"):
        raise ValueError(f"不支持的生成类型：{ext}")

    name = (filename or "").strip() or f"新建文档.{ext}"
    if not name.lower().endswith(f".{ext}"):
        name = f"{name}.{ext}"

    content = _blank_document(ext, sheets or [])
    return save_bytes(
        user_id=user_id,
        original_name=name,
        ext=ext,
        content=content,
        source="generated",
        session_id=session_id,
    )

# 生成xlsx或者docx文件并返回文件的二进制数据 ，blank只负责在内存中生成这个文件，创建文件是在save_bytes的write_bytes那里
def _blank_document(ext: str, sheets: list[str]) -> bytes:
    """生成空文档的二进制内容；只造空壳，内容由工具后续写入。"""
    buffer = io.BytesIO()

    # 生成一个空的docx文件
    if ext == "docx":
        # 极度聪明的懒加载（Lazy Loading），只有需要创建的时候才导入
        from docx import Document

        Document().save(buffer)

    # 生成一个空的xlsx文件
    elif ext == "xlsx":
        from openpyxl import Workbook
        wb = Workbook()   # 创建xlsx文件

        names = [name.strip()[:31] for name in sheets if name.strip()]
        if names:
            wb.remove(wb.active)  # 去掉默认的 Sheet，只保留用户要的工作表
            for name in names:
                wb.create_sheet(name)
        wb.save(buffer)
    else:
        raise ValueError(f"不支持的生成类型：{ext}")

    return buffer.getvalue()
