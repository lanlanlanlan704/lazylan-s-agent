# 请求体模型：修改与生成两个接口字段完全一致，共用一个。

from pydantic import BaseModel


class DocRequest(BaseModel):
    """一句话 + 可选会话。

    用于 POST /files/{file_id}/edit（修改）和 POST /files/generate（生成）。
    """

    question: str = ""
    session_id: str | None = None
    # 生成时指定的格式：docx / xlsx / pptx；留空则由模型自己判断
    output_type: str = ""
    # 是否套用学校模板（Word 扉页、PPT 每页校徽），默认套用
    use_template: bool = True
