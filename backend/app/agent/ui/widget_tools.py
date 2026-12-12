# Generative UI 工具：render_widget —— 模型按需把结构化数据渲染成卡片/图表。
#
# 与 ui/tools.py 的 open_ui 的区别：
#   - open_ui 让用户"去某个界面位置"，产出 ui_action；
#   - render_widget 只产出**本对话气泡里的卡片**，由前端纯 Vue+SVG 组件渲染。
#
# 安全边界：卡片数据在 models.build_widget 里按白名单校验——类型、字段、
# 条数、长度都有上限，HTML/SVG/脚本/外链字段一律拒绝。模型只能给结构化数据，
# 给不了任意标记，前端也就不存在注入面。

from app.agent.documents.registry import ToolError, tool
from app.agent.ui import models
from app.agent.ui.service import attach

RENDER_WIDGET_TOOL = "render_widget"


@tool
def render_widget(widget_type: str, title: str, data: dict, caption: str = "") -> dict:
    """把结构化数据渲染成对话里的可视化卡片（课表网格 / 选课候选 / 图表 / 键值卡片）。

    什么时候该用我：用户问课表、选课推荐、统计数据趋势、天气或录取分数这类
    "看一眼比读一段更清楚"的内容，且你已经拿到了真实数据时。单纯闲聊、
    只需要一段文字回答、或者手里没有真实数据（要靠编）时不要调用。
    widget_type 只支持：
      - schedule_grid：课表网格，data={"days":[{"weekday":1,"label":"周一",
        "items":[{"title":"课程名","subtitle":"教师","room":"A1-205",
        "start_period":1,"end_period":2}]}], "footer":"可选说明"}
      - course_picker：选课候选列表，data={"courses":[{"course_id":"C-001",
        "name":"课程名","teacher":"张老师","credits":3,"slots":["周一 第1-2节 A1-205"],
        "remaining":20,"enrolled":false,"conflict":false,"full":false,
        "tags":["推荐"]}], "intent":"enroll|drop","hint":"可选说明"}；
        intent 缺省 enroll（每行按钮「选这门」），列已选课程、方便退课时传 "drop"
        （每行按钮「退这门」）
      - chart：图表，data={"chart_type":"bar|line|pie","labels":["2023","2024"],
        "series":[{"name":"最低分","values":[560,561]}],"unit":"分"}；
        pie 只能有 1 组 series，values 个数必须与 labels 一致
      - kv_card：关键指标/天气/录取信息键值卡片，data={"items":[{"label":"天气",
        "value":"晴","emphasis":true}],"badge":"实时天气","footer":"来源"}
    title 是卡片标题（必填）；caption 是一句可选说明。所有文字只接受纯文本，
    不能带 HTML 标签；不要在 data 里放 html/script/style/href 等字段，会被拒绝。
    业务工具（课表、录取、天气）已经自带卡片时不需要再重复调用本工具。
    """
    try:
        widget = models.build_widget(widget_type, title, data, caption)
    except models.WidgetError as exc:
        raise ToolError(str(exc)) from None

    result = {
        "summary": f"已渲染{models.widget_label(widget['type'])}「{widget['title']}」",
        "widget_type": widget["type"],
        "widget_title": widget["title"],
    }
    return attach(result, widget)
