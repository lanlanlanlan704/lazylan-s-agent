# 工具注册表：把普通 Python 函数登记成模型可调用的工具。
# 形状对齐 MCP 的 tools/list（name / description / inputSchema / handler），
# 将来要包成 MCP server 时套一层即可。
#
# 为什么要有这个文件：模型不能执行代码，它只会说"我要调用 X，参数是这些"，
# 所以得有人负责两件事——把"你能干哪些事"告诉模型，以及在模型点名时真的把函数跑起来。
# 不抽这一层，会重复四份劳动：
#   1. 每个工具手写 JSON Schema，参数一改就漂移；这里从类型注解自动生成，永远同步。
#   2. 每个工具重复写 try/except；这里统一转成 {"ok": false, "error": ...} 回灌给模型，
#      模型看到原因自己调整，一次工具失败不会把整轮对话变成 500。
#   3. 做不了模式隔离：改文档时不该有"新建文件"的能力，生成文档时只该给创建类工具，
#      需要一张全局花名册才能按场景挑子集。
#   4. 安全策略没地方落：模型拿的是原文件 ID，后端只允许改副本，
#      "把 ID 悄悄换成副本"必须发生在所有工具调用的必经之路上，也就是 execute() 里。
#
# 它具体做三件事：登记（@tool）、导出（openai_tools，可带名单过滤）、
# 执行（execute：查表 → 校验参数 → 换 file_id → 调用 → 兜住所有异常）。
#
# 边界：不是每个模块都要有。只有"模型自己选工具、且工具不止一两个"时才划算；
# chat/ 那种固定流程（查知识库 → 调模型）直接调 service 函数更清楚。

import inspect
import json
import logging
from contextvars import ContextVar
from typing import Any, Callable, get_type_hints

from pydantic import create_model

#给当前这个文件（也就是 registry.py）发了一个“专属的日记本（日志记录器）”，名字叫 registry。
#当你以后想看程序运行记录时，只要看到日志里写着 [app.agent.documents.registry]，你就知道是当前这个文件打的报告。
logger = logging.getLogger(__name__)

#它是一个“隐形的口袋”，专门用来装当前正在跟智能体聊天的用户的 user_id（身份证号）。这代码的本质是定义了一个不普通的变量，定义了一个上下文变量
# 工具执行期间的用户身份；由循环层在每次请求开始前设置
_current_user: ContextVar[str] = ContextVar("doc_tool_user", default="") # ContextVars上下文变量：就是随着环境变化，自动跟着变化的变量。
# 工具执行期间的用户名（学生的用户名就是学号，排课工具据此找学生档案）
_current_username: ContextVar[str] = ContextVar("tool_user_name", default="")
# 工具执行期间的角色（student / teacher / admin / visitor），用于工具里做角色判断
_current_role: ContextVar[str] = ContextVar("tool_user_role", default="")
# 文件ID重定向映射表（{原文件ID: 工作副本ID}），配合ContextVar并发隔离，底层自动替换ID以防止大模型改坏原文件。
# 工作原理是替换模型修改的文件id，从而修改的是文件的副本
# 文件 ID 重定向：模型可能拿着原文件 ID 调用工具，统一改到工作副本上
_file_alias: ContextVar[dict] = ContextVar("doc_file_alias", default={})
# 当前请求所属的会话；文件产出时记下来，用于"来自哪次会话"
_session_id: ContextVar[str] = ContextVar("doc_session_id", default="")
# 本轮新建的文件 ID；生成模式收尾时据此决定保留还是清理空壳。
# 默认值必须是 None 而不是 []：可变默认对象会被所有上下文共享。
# 专门用来记录当前这一轮对话里，系统新建了哪些文件。
_created_files: ContextVar[list | None] = ContextVar("doc_created_files", default=None)
# 本轮通过检索工具收集到的候选依据（按 ref -> source dict 登记，供最终引用过滤）。
_turn_sources: ContextVar[dict | None] = ContextVar("turn_sources", default=None)
# 本轮检索工具返回给模型的文本依据（按 ref -> 原文文本登记，仅内存留存用于后验核查，不落库）。
_turn_evidence: ContextVar[dict | None] = ContextVar("turn_evidence", default=None)

# 全局工具花名册：存放所有已登记的工具信息（键为工具名，值为说明书与真实函数），供大模型选择和底层调度执行。
TOOLS: dict[str, dict] = {}


class ToolError(Exception):
    """工具的业务性失败：回灌给模型让它自己调整，不中断流程。"""


def set_current_user(user_id: str) -> None:
    _current_user.set(user_id)


def current_user() -> str:
    return _current_user.get()


def set_current_username(username: str) -> None:
    """记录当前用户名；学生账号的用户名就是学号，供排课工具认人。"""
    _current_username.set(username or "")


def current_username() -> str:
    return _current_username.get()


def set_current_role(role: str) -> None:
    """记录当前用户角色，供需要按角色限制的工具使用。"""
    _current_role.set(role or "")


def current_role() -> str:
    return _current_role.get()


def set_session(session_id: str | None) -> None:
    _session_id.set(session_id or "")


def current_session() -> str | None:
    return _session_id.get() or None


# 本轮的对话记录 ID；HITL 审批卡片据此关联到历史消息
_current_record_id: ContextVar[int | None] = ContextVar("tool_record_id", default=None)


def set_record_id(record_id: int | None) -> None:
    """记录本轮对话的记录 ID（审批卡片关联历史消息用）。"""
    _current_record_id.set(record_id)


def current_record_id() -> int | None:
    """本轮的对话记录 ID；非对话链路时为 None。"""
    return _current_record_id.get()


def set_file_alias(mapping: dict | None) -> None:
    """把原文件 ID 映射到工作副本 ID，避免模型直接改到原文件。"""
    _file_alias.set(dict(mapping or {}))


def begin_turn() -> None:
    """开始一轮：清空"本轮新建文件"的记录。"""
    _created_files.set([])


# 本轮生成的文件要不要套用学校模板（扉页、每页校徽）；由路由层在开始前设置
_template: ContextVar[bool] = ContextVar("doc_template", default=True)


def set_template(enabled: bool) -> None:
    """设置本轮是否套用学校模板。"""
    _template.set(bool(enabled))


def template_enabled() -> bool:
    """本轮是否套用学校模板。"""
    return _template.get()


# 本轮登录用户的学生档案（生成 Word 扉页时用）；没有档案时为 None
_profile: ContextVar[dict | None] = ContextVar("doc_profile", default=None)


def set_profile(profile: dict | None) -> None:
    """设置本轮的学生档案（姓名、学号、年级、学院）。"""
    _profile.set(profile)


def current_profile() -> dict | None:
    """本轮的学生档案；不是学生账号或没有档案时为 None。"""
    return _profile.get()

# 记住这一轮对话新生成的文件
def remember_created(file_id: str) -> None:
    """登记本轮新建的文件，供收尾时保留或清理。"""
    current = _created_files.get()
    # 如果现在还没创建过文件，就新建一个空的，并赋值给它
    if current is None:
        current = []
        _created_files.set(current)
    # 列表是引用传递，只要 set 过一次，后续直接 append 就能自动实时同步
    current.append(file_id)

# 获取本轮对话新建文件的id
def created_files() -> list[str]:
    """本轮已经新建的文件 ID，按创建顺序。"""
    return list(_created_files.get() or [])


def reset_turn_sources() -> None:
    """开启一轮对话时清空候选依据与后验核查原文登记表。"""
    _turn_sources.set({})
    _turn_evidence.set({})


def register_turn_source(
    prefix: str,
    source: dict,
    evidence_text: str | None = None,
) -> str:
    """登记一条本轮检索工具命中的候选依据，返回稳定编号（如 K1 / W1）。

    同一 doc_id 或 url 在同轮多跳检索中复用已有编号，避免重复展示。
    可选的 evidence_text 仅保存在内存 ContextVar 中供回答后验核查，不进入前端 sources。
    """
    current = _turn_sources.get()
    if current is None:
        current = {}
        _turn_sources.set(current)
    evidence_map = _turn_evidence.get()
    if evidence_map is None:
        evidence_map = {}
        _turn_evidence.set(evidence_map)

    doc_id = source.get("doc_id")
    url = source.get("url")
    for ref, existing in current.items():
        if doc_id and existing.get("doc_id") == doc_id:
            if evidence_text is not None and ref not in evidence_map:
                evidence_map[ref] = evidence_text
            return ref
        if url and existing.get("url") == url:
            if evidence_text is not None and ref not in evidence_map:
                evidence_map[ref] = evidence_text
            return ref

    count = sum(1 for ref in current if ref.startswith(prefix))
    ref = f"{prefix}{count + 1}"
    current[ref] = {"ref": ref, **source}
    if evidence_text is not None:
        evidence_map[ref] = evidence_text
    return ref


def turn_sources() -> dict[str, dict]:
    """读取本轮通过检索工具收集到的全部候选依据（ref -> source dict）。"""
    return dict(_turn_sources.get() or {})


def turn_evidence() -> dict[str, str]:
    """读取本轮检索工具返回给模型的原文文本（ref -> text），仅供后验核查使用。"""
    return dict(_turn_evidence.get() or {})


# 解析文件ID替身：如果存在重定向记录且能查到，返回工作副本ID；否则原样返回传入的原始ID。
def _resolve_alias(file_id: str) -> str:
    alias = _file_alias.get()
    return alias.get(file_id, file_id) if alias else file_id


# 实现内联引用 ：大白话就是把附件里面的内容直接粘贴进正文，再顺带删掉引用附件这句话，避免有些差的模型看不懂，做兼容性兜底
def _inline_refs(node: Any, defs: dict) -> Any:
    """把 $ref/$defs 递归展开成内联结构，照顾解析不了引用的模型。"""

    # isinstance(变量, 类型)，意思是：“这个变量，是不是属于这种类型？”
    if isinstance(node, dict):
        ref = node.get("$ref")
        # 检查这个指路牌，是不是指向了咱们内部的附件库
        if isinstance(ref, str) and ref.startswith("#/$defs/"):
            # ref.split("/")：拿一把刀，按斜杠 / 把这个字符串切开，变成一个列表：['#', '$defs', 'User'] ，并取得最后一个元素
            name = ref.split("/")[-1]
            # 继续递归
            return _inline_refs(defs.get(name, {}), defs)
        return {key: _inline_refs(value, defs) for key, value in node.items() if key != "$defs"}
    if isinstance(node, list):
        return [_inline_refs(item, defs) for item in node]
    return node


# ==============================================================================
# build_schema(fn: Callable)
# 【为什么需要这个“菜单(Schema)”？】
# 大模型只懂自然语言，不懂怎么调你的 Python 函数。必须给它一份标准的 JSON 说明书（菜单），
# 告诉它有哪些参数、是什么类型、哪个必填。它才能按格式“填空”，否则后端解析必崩。
#
# 【它是怎么全自动生成菜单的？】
# 1. 解剖函数：用 inspect 和 get_type_hints 扒出所有参数名、类型和默认值。
# 2. 动态造类：把参数信息丢给 Pydantic 的 create_model，在内存里瞬间捏个数据模型。
# 3. 吐出 JSON：调用 model_json_schema()，让 Pydantic 自动生成标准 JSON。
# 4. 打扫战场：用 _inline_refs 把嵌套引用展平，并删掉多余 title，生成最纯净的说明书。
# ==============================================================================
def _build_schema(fn: Callable) -> dict:
    """从函数签名与类型注解生成 inputSchema，绝不手写。"""

    # 获取函数参数的【类型注解】（例如 str, int），用于告诉大模型该传什么格式的数据。
    hints = get_type_hints(fn)
    # 获取函数完整的【参数签名】（包含参数名、默认值、顺序），用于判断参数是否必填。
    sig = inspect.signature(fn)

    fields: dict[str, tuple] = {}
    for name, param in sig.parameters.items():

        # annotation 是参数类型， default 是默认值
        annotation = hints.get(name, str)
        # 这里是fastapi的知识，首先所有参数肯定必填，所以若有些参数默认值为空则是...，代表必填
        # 若有些参数有默认值，那么即使不填也可以使用默认值，所以变成选填参数
        default = ... if param.default is inspect.Parameter.empty else param.default
        fields[name] = (annotation, default)

    if not fields:
        return {"type": "object", "properties": {}}

    # 根据提交的fields参数清单自动生成说明书
    model = create_model(f"{fn.__name__}_Params", **fields)
    schema = model.model_json_schema()
    defs = schema.get("$defs", {})
    schema = _inline_refs(schema, defs)
    schema.pop("title", None)
    return schema

# 给这个函数办“入职手续”，把它登记到全局大字典 TOOLS 里
def tool(fn: Callable) -> Callable:  # fn是function ，Callable是可被执行的东西
    """把一个函数登记成工具；docstring 会原样成为模型看到的说明，必填。"""

    # 提取并清洗函数的 docstring（说明书）：若没写注释则兜底为空字符串，防止后续操作报错；去除首尾多余空格和换行。
    description = (fn.__doc__ or "").strip()  # fn.__doc__就是函数里面用三引号 """ 写的注释
    if not description:
        raise ValueError(f"工具 {fn.__name__} 缺少 docstring，模型无法判断何时调用它")

    # 将工具的各项信息登记入全局字典 TOOLS 中：
    # name（工具名）和 description（说明书）以及 inputSchema（参数结构）是给大模型看的；
    # handler（真实的函数本体）是留给你自己的代码调用的。
    TOOLS[fn.__name__] = {
        "name": fn.__name__,
        "description": description,
        "inputSchema": _build_schema(fn),
        "handler": fn,
    }
    return fn
# ==============================================================================
# 【装饰器】@tool
#    为什么必须有 `return fn`？
#    Python 的 @tool 底层等价于 `fn = tool(fn)`（重新赋值）。
#    如果这里不写 `return fn`，默认会返回 None，导致原函数被覆盖成 None 被“吃掉”。
#    以后你在代码里再调用这个函数时，就会报错：'NoneType' object is not callable。
#    所以 `return fn` 是把原函数原封不动地还回去，保证它原有的功能不受影响。


# 返回一份工具清单出去，但把“真正干活的机器（函数本体）”藏了起来
def tool_specs() -> list[dict]:
    """注册表里的工具定义（MCP 形状，不含 handler）。"""
    return [
        {"name": item["name"], "description": item["description"], "inputSchema": item["inputSchema"]}
        for item in TOOLS.values()
    ]


#
def openai_tools(names: list[str] | None = None) -> list[dict]:
    """转成 OpenAI /chat/completions 认识的 tools 格式。

    names 给定时只导出这些工具（生成模式只暴露创建类工具），缺省导出全部。
    """
    entries = (
        list(TOOLS.values())
        if names is None
        else [TOOLS[name] for name in names if name in TOOLS]
    )
    return [
        {
            "type": "function",
            "function": {
                "name": item["name"],
                "description": item["description"],
                "parameters": item["inputSchema"],
            },
        }
        for item in entries
    ]

# 大模型调用tool执行对文档的操作的过程
def execute(name: str, arguments: str | dict | None) -> dict:
    """执行一个工具调用，永远返回可 JSON 序列化的结果，不向上抛异常。"""
    entry = TOOLS.get(name)
    if entry is None:
        return {"ok": False, "error": f"未知工具：{name}"}

    # arguments 是大模型调用函数时发来的具体参数
    if isinstance(arguments, str):
        try:
            args = json.loads(arguments or "{}")
        except json.JSONDecodeError:
            return {"ok": False, "error": "参数不是合法的 JSON"}
    else:
        args = dict(arguments or {})

    if not isinstance(args, dict):
        return {"ok": False, "error": "参数必须是 JSON 对象"}

    if isinstance(args.get("file_id"), str):
        args["file_id"] = _resolve_alias(args["file_id"])

    try:
        result = entry["handler"](**args)
    except ToolError as exc:
        return {"ok": False, "error": str(exc)}
    except TypeError as exc:
        return {"ok": False, "error": f"参数不匹配：{exc}"}
    except Exception:
        logger.exception("tool failed name=%s", name)
        return {"ok": False, "error": "工具执行失败"}

    if isinstance(result, dict):
        return {"ok": True, **result}
    return {"ok": True, "data": result}
