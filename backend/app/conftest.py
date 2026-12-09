# 测试默认走关键词检索，避免依赖本地向量索引和模型。
# 需要测向量的用例在用例内显式覆盖 KNOWLEDGE_BACKEND。

import os

os.environ.setdefault("KNOWLEDGE_BACKEND", "keyword")

# 测试默认关闭 rerank，避免依赖本地 rerank 模型
os.environ.setdefault("RERANK_ENABLED", "0")
