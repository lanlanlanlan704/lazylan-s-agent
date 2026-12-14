# 办公 Agent 组配置：读取 backend/.env，不碰公共 config.py。
# 模型接入走 OpenAI 兼容接口，换厂商只改环境变量。

import os
from pathlib import Path

from dotenv import load_dotenv

# backend/.env（已在 .gitignore 中排除）
ENV_FILE = Path(__file__).resolve().parents[2] / ".env"
load_dotenv(ENV_FILE)


def get_llm_settings() -> dict:
    """读取模型配置。

    LLM_BASE_URL：OpenAI 兼容接口地址，通常以 /v1 结尾
    LLM_API_KEY：接口密钥
    LLM_MODEL：模型名
    LLM_TIMEOUT：请求超时秒数
    """
    base_url = os.getenv("LLM_BASE_URL", "").strip()
    api_key = (
        os.getenv("LLM_API_KEY", "").strip()
        or os.getenv("OPENAI_API_KEY", "").strip()
    )
    model = os.getenv("LLM_MODEL", "").strip() or "gpt-4o-mini"

    # 只配了 OPENAI_API_KEY 时，默认走 OpenAI 官方地址
    if not base_url and os.getenv("OPENAI_API_KEY", "").strip():
        base_url = "https://api.openai.com/v1"

    try:
        timeout = float(os.getenv("LLM_TIMEOUT", "30"))
    except ValueError:
        timeout = 30.0

    return {
        "base_url": base_url,
        "api_key": api_key,
        "model": model,
        "timeout": timeout,
    }


def llm_temperature() -> float:
    """通用对话与写作的默认采样温度，限制在 0.0～2.0。"""
    try:
        value = float(os.getenv("LLM_TEMPERATURE", "0.2"))
    except ValueError:
        value = 0.2
    return max(0.0, min(2.0, value))


def llm_fact_temperature() -> float:
    """事实问答（知识库 / 排课 / 录取 / 天气）的保守采样温度，限制在 0.0～2.0。"""
    try:
        value = float(os.getenv("LLM_FACT_TEMPERATURE", "0.1"))
    except ValueError:
        value = 0.1
    return max(0.0, min(2.0, value))


def llm_stream_include_usage() -> bool:
    """流式请求是否带 stream_options.include_usage，让厂商在尾包返回真实 token 用量。

    默认开启；个别兼容接口不认这个字段时可设 LLM_STREAM_INCLUDE_USAGE=0 降级，
    此时用量退回本地估算（trace.usage_source=estimated）。
    """
    value = os.getenv("LLM_STREAM_INCLUDE_USAGE", "1").strip().lower()
    return value not in {"0", "false", "no", "off"}


def grounding_check_enabled() -> bool:
    """是否开启回答后验核查（检查具体数字/房间/电话是否在参考资料中出现），默认开启。"""
    value = os.getenv("GROUNDING_CHECK_ENABLED", "1").strip().lower()
    return value not in {"0", "false", "no", "off"}


def grounding_append_warning() -> bool:
    """回答后验核查发现未核实硬事实时，是否在回答末尾附加提醒，默认开启。"""
    value = os.getenv("GROUNDING_APPEND_WARNING", "1").strip().lower()
    return value not in {"0", "false", "no", "off"}


def web_search_enabled() -> bool:
    """联网搜索开关，默认开启。"""
    value = os.getenv("WEB_SEARCH_ENABLED", "1").strip().lower()
    return value not in {"0", "false", "no", "off"}


def web_search_max_results() -> int:
    """每次使用的搜索结果条数，限制在 1～50。"""
    try:
        count = int(os.getenv("WEB_SEARCH_MAX_RESULTS", "5"))
    except ValueError:
        count = 5
    return max(1, min(50, count))  # 默认 5 条，最多 50 条


def web_search_timeout() -> float:
    """搜索请求超时秒数。"""
    try:
        return float(os.getenv("WEB_SEARCH_TIMEOUT", "8"))
    except ValueError:
        return 8.0


def doc_edit_enabled() -> bool:
    """文档修改开关，默认开启。"""
    value = os.getenv("DOC_EDIT_ENABLED", "1").strip().lower()
    return value not in {"0", "false", "no", "off"}


def doc_max_upload_mb() -> int:
    """单个文档大小上限（MB）。"""
    try:
        value = int(os.getenv("DOC_MAX_UPLOAD_MB", "10"))
    except ValueError:
        value = 10
    return max(1, min(100, value))


def doc_max_context_chars() -> int:
    """read_document 一次返回的最大字符数。"""
    try:
        value = int(os.getenv("DOC_MAX_CONTEXT_CHARS", "20000"))
    except ValueError:
        value = 20000
    return max(500, min(200000, value))


def doc_max_pdf_pages() -> int:
    """PDF 读取的最大页数。"""
    try:
        value = int(os.getenv("DOC_MAX_PDF_PAGES", "20"))
    except ValueError:
        value = 20
    return max(1, min(200, value))


def doc_gen_enabled() -> bool:
    """文档生成开关，默认开启。"""
    value = os.getenv("DOC_GEN_ENABLED", "1").strip().lower()
    return value not in {"0", "false", "no", "off"}


def doc_keep_files() -> int:
    """每个用户保留的文件数上限，更早的记录与磁盘文件会被清理。"""
    try:
        value = int(os.getenv("DOC_KEEP_FILES", "20"))
    except ValueError:
        value = 20
    return max(1, min(200, value))


# 默认流式调用
def tool_call_mode() -> str:
    """工具调用模式：stream / nonstream / auto。"""
    value = os.getenv("TOOL_CALL_MODE", "stream").strip().lower()
    return value if value in {"stream", "nonstream", "auto"} else "stream"

# 处理上传以及修改得来的这些文档存储的位置
def doc_workspace_dir() -> Path:
    """文档落盘根目录，默认 backend/data/workspace。"""
    raw = os.getenv("DOC_WORKSPACE_DIR", "").strip()
    # 如果用户未配置路径，那么存储在默认路径，parent[2]是当前目录的上三级目录
    root = Path(raw) if raw else Path(__file__).resolve().parents[2] / "data" / "workspace"
    if not root.is_absolute():  # 如果root不是绝对路径，执行下面代码，在/backend下创建用户给出的路径
        root = Path(__file__).resolve().parents[2] / root
    return root


def pptx_skill_enabled() -> bool:
    """ppt-master 技能开关，默认开启。"""
    value = os.getenv("PPTX_SKILL_ENABLED", "1").strip().lower()
    return value not in {"0", "false", "no", "off"}


# ---------------------------------------------------------------- 语音输入（ASR）


def asr_enabled() -> bool:
    """语音输入总开关，默认开启。"""
    value = os.getenv("ASR_ENABLED", "1").strip().lower()
    return value not in {"0", "false", "no", "off"}


def asr_provider() -> str:
    """转写通道：funasr = 本地 Paraformer 模型；mock = 固定文本（测试 / 无模型演示）。"""
    value = os.getenv("ASR_PROVIDER", "funasr").strip().lower()
    return value if value in {"funasr", "mock"} else "funasr"


def asr_model_dir() -> Path:
    """Paraformer 模型目录，默认 backend/data/models/paraformer-zh。

    目录里需要 model.int8.onnx（或 model.onnx）和 tokens.txt。
    """
    raw = os.getenv("ASR_MODEL_DIR", "").strip()
    root = (
        Path(raw)
        if raw
        else Path(__file__).resolve().parents[2] / "data" / "models" / "paraformer-zh"
    )
    if not root.is_absolute():
        root = Path(__file__).resolve().parents[2] / root
    return root


def asr_language() -> str:
    """识别语言标记，默认 zh。"""
    return os.getenv("ASR_LANGUAGE", "zh").strip() or "zh"


def asr_max_seconds() -> int:
    """单次录音时长上限（秒），默认 60，限制在 5～300。"""
    try:
        value = int(os.getenv("ASR_MAX_SECONDS", "60"))
    except ValueError:
        value = 60
    return max(5, min(300, value))


def asr_max_mb() -> int:
    """上传音频大小上限（MB），默认 10，限制在 1～50。"""
    try:
        value = int(os.getenv("ASR_MAX_MB", "10"))
    except ValueError:
        value = 10
    return max(1, min(50, value))


def pptx_skill_python() -> str:
    """跑 ppt-master 用的解释器；留空则用后端进程自己的。

    相对路径按 backend/ 解析（子进程的 cwd 是用户沙箱目录，不能直接给相对路径）。
    """
    raw = os.getenv("PPTX_SKILL_PYTHON", "").strip()
    if not raw:
        return ""
    path = Path(raw)
    if not path.is_absolute():
        path = Path(__file__).resolve().parents[2] / path
    return str(path)


def pptx_skill_timeout() -> float:
    """单条 ppt-master 命令的超时秒数。"""
    try:
        value = float(os.getenv("PPTX_SKILL_TIMEOUT", "180"))
    except ValueError:
        value = 180.0
    return max(10.0, min(600.0, value))


def pptx_skill_dir() -> Path:
    """ppt-master 技能的安装目录（读它的说明文档用）。"""
    raw = os.getenv("PPTX_SKILL_DIR", "").strip()
    root = Path(raw) if raw else Path(__file__).resolve().parents[3] / ".claude" / "skills" / "ppt-master"
    if not root.is_absolute():
        root = Path(__file__).resolve().parents[3] / root
    return root


def schedule_enabled() -> bool:
    """排课功能开关，默认开启。"""
    value = os.getenv("SCHEDULE_ENABLED", "1").strip().lower()
    return value not in {"0", "false", "no", "off"}


def schedule_term() -> str:
    """当前学期标识，仅用于展示。"""
    return os.getenv("SCHEDULE_TERM", "2026-2027-1").strip() or "2026-2027-1"


# ---------------------------------------------------------------- HITL 人工审批


def hitl_enabled() -> bool:
    """高危写工具的人工审批开关，默认开启。

    关闭后写工具直接执行，行为回到接入审批流之前；
    直接调用工具函数的单元测试不在对话 Tool 链路中，不受此开关影响。
    """
    value = os.getenv("HITL_ENABLED", "1").strip().lower()
    return value not in {"0", "false", "no", "off"}


def hitl_ttl_seconds() -> int:
    """一条待审批记录的有效期（秒），超时后不能再被执行，默认 30 分钟。"""
    return _positive_int("HITL_TTL_SECONDS", 1800, 86400)


def injection_guard_enabled() -> bool:
    """间接提示词注入检测与边界隔离开关，默认开启。

    关闭时仅做边界包裹的降级由调用方决定；当前实现为总开关。
    """
    value = os.getenv("INJECTION_GUARD_ENABLED", "1").strip().lower()
    return value not in {"0", "false", "no", "off"}


# ---------------------------------------------------------------- 学校标识

# 部署到具体学校时在 .env 里改这两项，提示词、检索过滤、天气别名与文档扉页会一起生效
DEFAULT_SCHOOL_NAME = "示例大学"
DEFAULT_CAMPUS_NAME = "主校区"


def school_name() -> str:
    """学校全称，用于提示词、检索过滤与文档扉页，默认「示例大学」。"""
    return os.getenv("APP_SCHOOL_NAME", "").strip() or DEFAULT_SCHOOL_NAME


def campus_name() -> str:
    """校区名，用于知识库与联网过滤，默认「主校区」。"""
    return os.getenv("APP_CAMPUS_NAME", "").strip() or DEFAULT_CAMPUS_NAME


def _positive_int(name: str, default: int, maximum: int) -> int:
    try:
        value = int(os.getenv(name, str(default)))
    except ValueError:
        value = default
    return max(1, min(maximum, value))


def _positive_int_min(name: str, default: int, minimum: int = 1) -> int:
    """读取正整数并保证不小于 minimum；用于上限类配置。"""
    try:
        value = int(os.getenv(name, str(default)))
    except ValueError:
        value = default
    return max(minimum, value)


def memory_user_enabled() -> bool:
    """跨会话用户长期记忆开关，默认开启。"""
    value = os.getenv("MEMORY_USER_ENABLED", "1").strip().lower()
    return value not in {"0", "false", "no", "off"}


def mcp_weather_enabled() -> bool:
    """天气 MCP 工具开关，默认关闭；开启后需安装了 mcp 依赖。

    默认关的原因：mcp 是可选依赖，没装的机器上开它只会每轮问天气时多一次
    无用的工具列表拉取。本地要体验 MCP 时在 .env 里设 MCP_WEATHER_ENABLED=1。
    """
    value = os.getenv("MCP_WEATHER_ENABLED", "0").strip().lower()
    return value not in {"0", "false", "no", "off"}


def ui_actions_enabled() -> bool:
    """界面动作开关，默认开启：关闭后不挂界面工具，前端发来的界面状态被忽略。"""
    value = os.getenv("UI_ACTIONS_ENABLED", "1").strip().lower()
    return value not in {"0", "false", "no", "off"}


def ui_widgets_enabled() -> bool:
    """Generative UI 卡片开关，默认开启：关闭后不挂 render_widget，
    业务工具也不再附带卡片，SSE 不产生 ui_widget 事件（其余行为不变）。"""
    value = os.getenv("UI_WIDGETS_ENABLED", "1").strip().lower()
    return value not in {"0", "false", "no", "off"}


def memory_user_limit() -> int:
    """每轮最多注入的用户级长期记忆条数。"""
    return _positive_int("MEMORY_USER_LIMIT", 20, 100)


def memory_user_max_length() -> int:
    """单条用户级长期记忆的最大字符数。"""
    return _positive_int("MEMORY_USER_MAX_LENGTH", 500, 5000)


def memory_user_max_items() -> int:
    """单个用户最多保留的长期记忆条数。"""
    return _positive_int("MEMORY_USER_MAX_ITEMS", 200, 5000)


# ---------------------------------------------------------------- 上下文预算与压缩


def _positive_float(name: str, default: float, minimum: float, maximum: float) -> float:
    try:
        value = float(os.getenv(name, str(default)))
    except ValueError:
        value = default
    return max(minimum, min(maximum, value))


def context_window_tokens() -> int:
    """实际所用模型的上下文上限（token）。"""
    return _positive_int_min("CONTEXT_WINDOW_TOKENS", 1048576, 1000)


def context_compact_ratio() -> float:
    """软阈值占窗口的比例。"""
    return _positive_float("CONTEXT_COMPACT_RATIO", 0.75, 0.1, 0.99)


def context_compact_max_tokens() -> int:
    """软阈值绝对封顶：1M 窗口下不能攒到 75 万才压。"""
    return _positive_int_min("CONTEXT_COMPACT_MAX_TOKENS", 150000, 1000)


def context_output_reserve() -> int:
    """为本次回答预留的 token。"""
    return _positive_int_min("CONTEXT_OUTPUT_RESERVE", 32000, 100)


def context_keep_tokens() -> int:
    """压缩后原样保留的最近原文量。"""
    return _positive_int_min("CONTEXT_KEEP_TOKENS", 15000, 100)


def context_prune_keep_turns() -> int:
    """剪枝保留工具结果的最近轮数。"""
    return _positive_int_min("CONTEXT_PRUNE_KEEP_TURNS", 10, 0)


def context_prune_min_chars() -> int:
    """超过此字符数的工具返回体才做占位。"""
    return _positive_int_min("CONTEXT_PRUNE_MIN_CHARS", 2000, 10)


def context_summary_soft_limit() -> int:
    """热摘要软建议字数：写进提示词，引导模型写短。"""
    return _positive_int_min("CONTEXT_SUMMARY_SOFT_LIMIT", 3000, 100)


def context_summary_hard_limit() -> int:
    """热摘要硬顶字数：超过判压缩失败并重试，重试用尽则截断。

    必须大于软建议；配置颠倒时以软建议为下限修正。
    """
    hard = _positive_int_min("CONTEXT_SUMMARY_HARD_LIMIT", 6000, 100)
    return max(hard, context_summary_soft_limit())


def context_compact_threshold() -> int:
    """生效的软阈值：min(窗口×比例, 绝对封顶)。"""
    by_ratio = int(context_window_tokens() * context_compact_ratio())
    return min(by_ratio, context_compact_max_tokens())


# ---------------------------------------------------------------- 历史检索


def retrieval_default_limit() -> int:
    """search_history 默认返回条数。"""
    return _positive_int_min("RETRIEVAL_DEFAULT_LIMIT", 5, 1)


def retrieval_max_limit() -> int:
    """search_history 硬上限，代码内强制。"""
    return _positive_int_min("RETRIEVAL_MAX_LIMIT", 10, 1)


def retrieval_max_per_session() -> int:
    """scope=other 时单个会话最多贡献几条结果。"""
    return _positive_int_min("RETRIEVAL_MAX_PER_SESSION", 2, 1)


def retrieval_time_halflife_days() -> float:
    """粗排时间衰减半衰期（天）。"""
    return _positive_float("RETRIEVAL_TIME_HALFLIFE_DAYS", 30.0, 1.0, 3650.0)


def list_sessions_default_limit() -> int:
    """list_sessions 默认返回条数。"""
    return _positive_int_min("LIST_SESSIONS_DEFAULT_LIMIT", 20, 1)


def list_sessions_max_limit() -> int:
    """list_sessions 硬上限。"""
    return _positive_int_min("LIST_SESSIONS_MAX_LIMIT", 30, 1)


# ---------------------------------------------------------------- 图像理解（Vision）


def vision_enabled() -> bool:
    """图片理解总开关，默认开启。"""
    value = os.getenv("VISION_ENABLED", "1").strip().lower()
    return value not in {"0", "false", "no", "off"}


def vision_max_images() -> int:
    """单轮最多图片数。"""
    return _positive_int("VISION_MAX_IMAGES", 4, 10)


def vision_max_mb() -> int:
    """单张图片大小上限（MB）。"""
    return _positive_int("VISION_MAX_MB", 10, 50)


def vision_max_pixels() -> int:
    """重编码后最长边像素。"""
    return _positive_int("VISION_MAX_PIXELS", 2048, 4096)


def vision_detail() -> str:
    """图片细节档位：low / high / original / auto。"""
    value = os.getenv("VISION_DETAIL", "auto").strip().lower()
    return value if value in {"low", "high", "original", "auto"} else "auto"


def vision_settings() -> dict:
    """视觉模型配置；VISION_* 留空时复用 LLM_*。"""
    llm = get_llm_settings()
    try:
        timeout = float(os.getenv("VISION_TIMEOUT", "") or llm["timeout"])
    except ValueError:
        timeout = llm["timeout"]

    return {
        "base_url": os.getenv("VISION_BASE_URL", "").strip() or llm["base_url"],
        "api_key": os.getenv("VISION_API_KEY", "").strip() or llm["api_key"],
        "model": os.getenv("VISION_MODEL", "").strip() or llm["model"],
        "timeout": timeout,
    }


# ---------------------------------------------------------------- 知识库向量化


def knowledge_backend() -> str:
    """知识库检索后端：auto = 向量可用则用，否则关键词；keyword；lancedb。"""
    value = os.getenv("KNOWLEDGE_BACKEND", "auto").strip().lower()
    return value if value in {"auto", "keyword", "lancedb"} else "auto"


def lancedb_dir() -> Path:
    """LanceDB 数据目录，默认 backend/data/lancedb。"""
    raw = os.getenv("LANCEDB_DIR", "").strip()
    root = Path(raw) if raw else Path(__file__).resolve().parents[2] / "data" / "lancedb"
    if not root.is_absolute():
        root = Path(__file__).resolve().parents[2] / root
    return root


def knowledge_table() -> str:
    """LanceDB 表名。"""
    return os.getenv("KNOWLEDGE_TABLE", "knowledge_chunks").strip() or "knowledge_chunks"


def embedding_model_dir() -> Path:
    """本地嵌入模型目录，默认 backend/data/models/bge-small-zh-v1.5。"""
    raw = os.getenv("EMBEDDING_MODEL_DIR", "").strip()
    root = (
        Path(raw)
        if raw
        else Path(__file__).resolve().parents[2] / "data" / "models" / "bge-small-zh-v1.5"
    )
    if not root.is_absolute():
        root = Path(__file__).resolve().parents[2] / root
    return root


def embedding_dim() -> int:
    """嵌入向量维度，bge-small-zh 为 512。"""
    return _positive_int("EMBEDDING_DIM", 512, 4096)


def embedding_threads() -> int:
    """ONNX 推理线程数。"""
    return _positive_int("EMBEDDING_THREADS", 2, 16)


def knowledge_top_k() -> int:
    """最终返回的知识库文档数。"""
    return _positive_int("KNOWLEDGE_TOP_K", 2, 10)


def knowledge_candidates() -> int:
    """向量检索先取的候选块数。"""
    return _positive_int("KNOWLEDGE_CANDIDATES", 12, 100)


def knowledge_min_score() -> float:
    """低于该分数的块丢弃（0～1）。"""
    try:
        value = float(os.getenv("KNOWLEDGE_MIN_SCORE", "0.3"))
    except ValueError:
        value = 0.3
    return max(0.0, min(1.0, value))


def knowledge_strong_score() -> float:
    """没有关键词命中时，向量分数要达到这个值才采纳，避免无关问题硬凑。"""
    try:
        value = float(os.getenv("KNOWLEDGE_STRONG_SCORE", "0.55"))
    except ValueError:
        value = 0.55
    return max(0.0, min(1.0, value))


def knowledge_fts_enabled() -> bool:
    """是否启用 FTS 全文检索；关闭时只走向量 + 关键词。"""
    value = os.getenv("KNOWLEDGE_FTS_ENABLED", "1").strip().lower()
    return value not in {"0", "false", "no", "off"}


def knowledge_fts_min_top_score() -> float:
    """FTS 最高分低于该值时视为没有可信结果，整路返回空。"""
    try:
        value = float(os.getenv("KNOWLEDGE_FTS_MIN_TOP_SCORE", "3.5"))
    except ValueError:
        value = 3.5
    return max(0.0, value)


def knowledge_fts_min_ratio() -> float:
    """同一批 FTS 结果里，低于最高分该比例的块丢弃。"""
    try:
        value = float(os.getenv("KNOWLEDGE_FTS_MIN_RATIO", "0.4"))
    except ValueError:
        value = 0.4
    return max(0.0, min(1.0, value))


def knowledge_rrf_k() -> int:
    """RRF 的 k 常数，越大名次差距越平滑。"""
    return _positive_int("KNOWLEDGE_RRF_K", 60, 1000)


def knowledge_chunk_size() -> int:
    """切块最大字符数。"""
    return _positive_int("KNOWLEDGE_CHUNK_SIZE", 400, 4000)


def knowledge_chunk_overlap() -> int:
    """相邻块重叠字符数，必须小于块大小。"""
    value = _positive_int("KNOWLEDGE_CHUNK_OVERLAP", 50, 500)
    return min(value, knowledge_chunk_size() - 1)


def knowledge_files_dir() -> Path:
    """知识库原文目录，默认 backend/data/knowledge/files。"""
    raw = os.getenv("KNOWLEDGE_FILES_DIR", "").strip()
    root = (
        Path(raw)
        if raw
        else Path(__file__).resolve().parents[2] / "data" / "knowledge" / "files"
    )
    if not root.is_absolute():
        root = Path(__file__).resolve().parents[2] / root
    return root


def knowledge_max_file_mb() -> int:
    """单个知识库文件的大小上限（MB）。"""
    return _positive_int("KNOWLEDGE_MAX_FILE_MB", 20, 200)


def knowledge_max_chunks() -> int:
    """单个文件切块上限，超过截断，防止超大文档拖垮索引。"""
    return _positive_int("KNOWLEDGE_MAX_CHUNKS", 800, 5000)


def knowledge_clean_min_retain_ratio() -> float:
    """清洗后正文保留率低于该值时写入高危警告。"""
    try:
        value = float(os.getenv("KNOWLEDGE_CLEAN_MIN_RETAIN_RATIO", "0.5"))
    except ValueError:
        value = 0.5
    return max(0.0, min(1.0, value))


def knowledge_clean_strict() -> bool:
    """开启后保留率告警直接阻断入库，需管理员确认后放行。"""
    value = os.getenv("KNOWLEDGE_CLEAN_STRICT", "0").strip().lower()
    return value not in {"0", "false", "no", "off", ""}


def knowledge_header_min_pages() -> int:
    """页眉判定：同一归一化行至少出现在多少页。"""
    return _positive_int("KNOWLEDGE_HEADER_MIN_PAGES", 3, 100)


def knowledge_header_min_ratio() -> float:
    """页眉判定：同一归一化行至少占总页数的比例。"""
    try:
        value = float(os.getenv("KNOWLEDGE_HEADER_MIN_RATIO", "0.15"))
    except ValueError:
        value = 0.15
    return max(0.0, min(1.0, value))


def knowledge_toc_ratio() -> float:
    """目录页判定：整页「引导符 + 页码」行占比达到该值就整页丢弃。"""
    try:
        value = float(os.getenv("KNOWLEDGE_TOC_RATIO", "0.4"))
    except ValueError:
        value = 0.4
    return max(0.0, min(1.0, value))


def knowledge_toc_header_ratio() -> float:
    """目录页判定：首行是「目录」时，后续行里像目录行的比例阈值。

    首行明写「目录」已经是强信号，所以这个阈值比只靠引导符的 0.4 更松，
    避免目录页混入少量正文时漏判。
    """
    try:
        value = float(os.getenv("KNOWLEDGE_TOC_HEADER_RATIO", "0.3"))
    except ValueError:
        value = 0.3
    return max(0.0, min(1.0, value))


def knowledge_embed_batch_size() -> int:
    """入库分批编码时的批大小。"""
    return _positive_int("KNOWLEDGE_EMBED_BATCH_SIZE", 32, 512)


def knowledge_child_chunk_size() -> int:
    """父子块模式下子块（检索粒度）的最大字数。"""
    return _positive_int("KNOWLEDGE_CHILD_CHUNK_SIZE", 220, 2000)


def knowledge_child_chunk_overlap() -> int:
    """子块之间的重叠字数。"""
    value = _positive_int("KNOWLEDGE_CHILD_CHUNK_OVERLAP", 30, 500)
    return min(value, knowledge_child_chunk_size() - 1)


def knowledge_parent_chunk_size() -> int:
    """父块（模型阅读粒度）的目标字数。"""
    return _positive_int("KNOWLEDGE_PARENT_CHUNK_SIZE", 900, 8000)


def knowledge_max_parents_per_doc() -> int:
    """Small-to-Big 每篇最多返回的去重父块数。"""
    return _positive_int("KNOWLEDGE_MAX_PARENTS_PER_DOC", 2, 20)


def knowledge_max_chars_per_doc() -> int:
    """单篇知识文档送进模型上下文的字符硬上限。"""
    return _positive_int("KNOWLEDGE_MAX_CHARS_PER_DOC", 1800, 20000)


def knowledge_max_total_chars() -> int:
    """单轮全部知识库返回内容的总字符预算上限。"""
    return _positive_int("KNOWLEDGE_MAX_TOTAL_CHARS", 3600, 40000)


def knowledge_table_rows_per_chunk() -> int:
    """表格父块切子块时每块的表格行数。"""
    return _positive_int("KNOWLEDGE_TABLE_ROWS_PER_CHUNK", 10, 200)


def knowledge_table_window_rows() -> int:
    """超大表格裁剪时命中行上下保留的行数。"""
    return _positive_int("KNOWLEDGE_TABLE_WINDOW_ROWS", 2, 50)


def knowledge_low_confidence_score() -> float:
    """重排最高分低于该值时标记低置信（需高于 RERANK_MIN_SCORE 才能命中边界文档）。"""
    try:
        value = float(os.getenv("KNOWLEDGE_LOW_CONFIDENCE_SCORE", "0.08"))
    except ValueError:
        value = 0.08
    return max(0.0, min(1.0, value))


def knowledge_versions_enabled() -> bool:
    """是否启用时间版本过滤；关闭后忽略版本字段，行为回到单一列表。"""
    value = os.getenv("KNOWLEDGE_VERSIONS_ENABLED", "1").strip().lower()
    return value not in {"0", "false", "no", "off"}


def knowledge_timezone() -> str:
    """版本生效窗口判定所用时区，默认 Asia/Shanghai。"""
    return os.getenv("KNOWLEDGE_TIMEZONE", "Asia/Shanghai").strip() or "Asia/Shanghai"


def knowledge_archive_fallback() -> bool:
    """当前有效窗口无命中时，是否回退检索历史归档版本。"""
    value = os.getenv("KNOWLEDGE_ARCHIVE_FALLBACK", "1").strip().lower()
    return value not in {"0", "false", "no", "off"}


def knowledge_rewrite_enabled() -> bool:
    """检索为空时是否让模型改写问题再试，默认开启（模型未配置时自动跳过）。"""
    value = os.getenv("KNOWLEDGE_REWRITE_ENABLED", "1").strip().lower()
    return value not in {"0", "false", "no", "off"}


def knowledge_rewrite_on_rerank_empty() -> bool:
    """第一轮候选被重排全部淘汰后，是否触发一次向量改写兜底，默认开启。"""
    value = os.getenv("KNOWLEDGE_REWRITE_ON_RERANK_EMPTY", "1").strip().lower()
    return value not in {"0", "false", "no", "off"}


def knowledge_tool_enabled() -> bool:
    """是否把知识库/联网检索交给模型按需调工具触发，默认开启。"""
    value = os.getenv("KNOWLEDGE_TOOL_ENABLED", "1").strip().lower()
    return value not in {"0", "false", "no", "off"}


def rerank_enabled() -> bool:
    """是否启用 rerank 重排，默认开启；可用 RERANK_ENABLED=0 关闭。"""
    value = os.getenv("RERANK_ENABLED", "1").strip().lower()
    return value not in {"0", "false", "no", "off"}


def rerank_min_score() -> float:
    """重排后低于该分数的文档直接丢弃；0 表示不拒答。"""
    try:
        value = float(os.getenv("RERANK_MIN_SCORE", "0.01"))
    except ValueError:
        value = 0.01
    return max(0.0, min(1.0, value))


def rerank_model_dir() -> Path:
    """rerank 模型目录，默认 backend/data/models/bge-reranker-base。"""
    raw = os.getenv("RERANK_MODEL_DIR", "").strip()
    root = (
        Path(raw)
        if raw
        else Path(__file__).resolve().parents[2] / "data" / "models" / "bge-reranker-base"
    )
    if not root.is_absolute():
        root = Path(__file__).resolve().parents[2] / root
    return root


def rerank_top_n() -> int:
    """第一轮召回多少篇文档进入重排。"""
    return _positive_int("RERANK_TOP_N", 10, 50)


def rerank_max_length() -> int:
    """rerank 输入的最大 token 数。"""
    return _positive_int("RERANK_MAX_LENGTH", 512, 1024)


def rerank_threads() -> int:
    """rerank ONNX 推理线程数。"""
    return _positive_int("RERANK_THREADS", 2, 16)
