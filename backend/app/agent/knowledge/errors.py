# 知识库接口的业务异常：路由层统一翻译成 {code, message, data}。

class KnowledgeError(Exception):
    """code 与契约里的错误码一致；message 直接展示给前端。"""

    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
