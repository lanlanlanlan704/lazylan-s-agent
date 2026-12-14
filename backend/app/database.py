# 公共数据库连接：整个后端共用一个数据库（本地 SQLite，部署可换 MySQL）。
# 各模块只定义自己的模型（models.py），表结构统一在 init_db() 时创建。

import os
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

_DEFAULT_DB_PATH = Path(__file__).resolve().parents[1] / "data" / "campus.db"

# 同一个 URL 复用同一个 engine，避免重复创建连接池
_engines: dict[str, object] = {}


def database_url() -> str:
    """优先使用完整连接串 APP_DATABASE_URL，否则用 SQLite 文件路径 APP_DB_PATH。"""
    url = os.getenv("APP_DATABASE_URL", "").strip()
    if url:
        return url

    path = Path(os.getenv("APP_DB_PATH", str(_DEFAULT_DB_PATH)))
    path.parent.mkdir(parents=True, exist_ok=True)
    return f"sqlite:///{path}"


def get_engine():
    url = database_url()
    engine = _engines.get(url)
    if engine is None:
        engine = create_engine(
            url,
            # SQLite 默认不允许跨线程使用同一连接；FastAPI 可能在不同线程处理请求
            connect_args={"check_same_thread": False} if url.startswith("sqlite") else {},
        )
        _engines[url] = engine
    return engine


def get_session() -> Session:
    """新建一个数据库会话，用完需关闭（推荐用 with）。"""
    return sessionmaker(bind=get_engine(), autoflush=False, autocommit=False)()


class Base(DeclarativeBase):
    """所有数据模型的基类。"""


def init_db() -> None:
    """按模型定义建表；表已存在时不会重复创建。"""
    from app.agent.chat import models as agent_models  # noqa: F401
    from app.agent.memory import models as memory_models  # noqa: F401
    from app.auth import models as auth_models  # noqa: F401

    # 老库先改名（colleges → departments、college_id → department_id）
    from app.auth import departments

    departments.migrate_legacy()

    Base.metadata.create_all(bind=get_engine())

    from app.agent.chat import store as chat_store

    chat_store.ensure_record_columns()

    departments.ensure_departments()
    departments.ensure_profile_columns()

    # 检索索引是裸 FTS5 虚拟表；建表失败只告警，不影响聊天
    try:
        from app.agent.chat import fts

        fts.ensure_table()
    except Exception:
        import logging

        logging.getLogger(__name__).exception("FTS 索引初始化失败")


def dispose_engines() -> None:
    """关闭并清空连接池，测试结束后释放数据库文件。"""
    for engine in _engines.values():
        engine.dispose()
    _engines.clear()
