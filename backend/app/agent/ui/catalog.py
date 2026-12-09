# 目的地清单（给模型看的一半）：id、标题、用途、位置文字、可见角色。
#
# 位置文字只在这里写一份，随 ui_action 事件下发给前端导航卡片，模型复述同一份原文，
# 避免"模型自己描述的位置"和"实际位置"对不上。
# 前端对应文件：frontend/src/views/agent/ui/destinations.js，两边 id 由测试校验一致。

ROLE_ALL = ("student", "teacher", "admin", "visitor")

# 每条：id / title（卡片标题）/ desc（给模型判断用途）/ roles / location（字符串或按角色的字典）
DESTINATIONS = [
    {
        "id": "profile.password",
        "title": "修改密码",
        "desc": "修改登录密码",
        "roles": ROLE_ALL,
        "location": "个人空间页 → 顶部右侧「修改个人信息」→ 弹窗下半部分「密码」",
    },
    {
        "id": "profile.avatar",
        "title": "修改头像",
        "desc": "更换个人头像",
        "roles": ROLE_ALL,
        "location": "个人空间页 → 顶部右侧「修改个人信息」→ 弹窗上半部分「头像」",
    },
    {
        "id": "profile.timetable",
        "title": "我的课表（整周）",
        "desc": "查看本学期每周的上课安排",
        "roles": ("student",),
        "location": "个人空间页 →「我的课表」卡片 →「查看课表」弹窗",
    },
    {
        "id": "profile.teaching",
        "title": "我的任教课程（整周）",
        "desc": "教师查看自己任教的课程与上课时段",
        "roles": ("teacher",),
        "location": "个人空间页 →「我的课程」卡片 →「查看课程」弹窗",
    },
    {
        "id": "profile.files",
        "title": "我的文件",
        "desc": "查看上传和生成过的文档",
        "roles": ("student", "teacher"),
        "location": "个人空间页 →「我的文件」卡片 →「查看文件」弹窗",
    },
    {
        "id": "profile.memories",
        "title": "我的记忆",
        "desc": "查看或删除助手记住的跨会话信息，用户问“你记住了什么”时打开",
        "roles": ROLE_ALL,
        "location": "个人空间页中部「我的记忆」面板",
    },
    {
        "id": "profile.admin_users",
        "title": "用户管理",
        "desc": "管理员管理账号、重置密码",
        "roles": ("admin",),
        "location": "个人空间页下方「用户管理」面板",
    },
    {
        "id": "profile.knowledge_files",
        "title": "知识库文件",
        "desc": "管理员查看知识库里的文件",
        "roles": ("admin",),
        "location": "个人空间页下方「知识库文件」面板",
    },
    {
        "id": "assistant.files",
        "title": "助手里的文件列表",
        "desc": "在助手窗口打开文件列表，选中一份可以让我修改",
        "roles": ("student", "teacher"),
        "location": "助手窗口顶部「我的文件」按钮弹出的列表",
    },
]

_BY_ID = {item["id"]: item for item in DESTINATIONS}


def exists(target: str) -> bool:
    """清单里是否有这个 id（不看角色）。"""
    return target in _BY_ID


def location_for(item: dict, role: str) -> str:
    """取该条目对当前角色的位置文字；按角色配置时优先匹配，否则取第一条。"""
    location = item["location"]
    if isinstance(location, str):
        return location
    if role in location:
        return location[role]
    return next(iter(location.values()), "")


def for_role(role: str) -> list[dict]:
    """当前角色能去的目的地（带解析好的 location），供系统提示与校验共用。"""
    result = []
    for item in DESTINATIONS:
        if role in item["roles"]:
            result.append({**item, "location": location_for(item, role)})
    return result


def get(target: str, role: str) -> dict | None:
    """按 id 取当前角色能去的目的地；不存在或无权时返回 None。"""
    item = _BY_ID.get(target)
    if item is None or role not in item["roles"]:
        return None
    return {**item, "location": location_for(item, role)}
