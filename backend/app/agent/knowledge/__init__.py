# 本地知识库包。

from app.agent.knowledge.data import KNOWLEDGE_BASE
from app.agent.knowledge.service import search
from app.agent.knowledge.tools import (
    KNOWLEDGE_TOOL_NAMES,
    with_knowledge_tools,
)

__all__ = [
    "KNOWLEDGE_BASE",
    "KNOWLEDGE_TOOL_NAMES",
    "search",
    "with_knowledge_tools",
]
