# 录取分数数据：本校近年各省最低录取分（校名走 APP_SCHOOL_NAME，见 agent/config.py）。
#
# 来源是第三方汇总站（掌上高考、大考100、6617、大学生必备网等）交叉核对，
# 不保证与各省考试院公布完全一致，接口返回时必须带 DISCLAIMER。
# 口径说明：各省批次命名不统一（一本/二本、物理类/历史类、专业组），跨省不可直接横向比较。

# 默认校名；实际取值走 APP_SCHOOL_NAME，由 service.query 在调用时读取
SCHOOL = "示例大学"
UPDATED_AT = "2026-11"

DISCLAIMER = (
    "数据来自第三方公开汇总（掌上高考、大考100、6617 等），仅供参考，"
    "与各省考试院、学校招生网公布的可能存在出入，填报请以官方数据为准。"
)

# 五年区间，用于提示哪些年份没收录
YEAR_RANGE = [2020, 2021, 2022, 2023, 2024]

# 全国省级行政区，用于识别用户回复的地区名（即使没有数据也能识别）
ALL_PROVINCES = [
    "北京", "天津", "河北", "山西", "内蒙古",
    "辽宁", "吉林", "黑龙江", "上海", "江苏",
    "浙江", "安徽", "福建", "江西", "山东",
    "河南", "湖北", "湖南", "广东", "广西",
    "海南", "重庆", "四川", "贵州", "云南",
    "西藏", "陕西", "甘肃", "青海", "宁夏", "新疆",
]

# 一条记录 = 某省某年某一科类/批次的取低分
# max_score 只在专业组有区间时使用，否则与 min_score 相同
RECORDS = [
    # 浙江（省内，综合改革）
    {"province": "浙江", "year": 2020, "category": "综合", "batch": "平行录取一段", "min_score": 543, "max_score": 543, "note": ""},
    {"province": "浙江", "year": 2021, "category": "综合", "batch": "平行录取一段", "min_score": 543, "max_score": 543, "note": ""},
    {"province": "浙江", "year": 2022, "category": "综合", "batch": "平行录取一段", "min_score": 547, "max_score": 547, "note": ""},
    {"province": "浙江", "year": 2023, "category": "综合", "batch": "平行录取一段", "min_score": 560, "max_score": 560, "note": ""},
    {"province": "浙江", "year": 2024, "category": "综合", "batch": "平行录取一段", "min_score": 561, "max_score": 561, "note": ""},

    # 河南（传统高考，一本）
    {"province": "河南", "year": 2022, "category": "理科", "batch": "本科一批", "min_score": 540, "max_score": 540, "note": ""},
    {"province": "河南", "year": 2022, "category": "文科", "batch": "本科一批", "min_score": 543, "max_score": 543, "note": ""},
    {"province": "河南", "year": 2023, "category": "理科", "batch": "本科一批", "min_score": 549, "max_score": 549, "note": ""},
    {"province": "河南", "year": 2023, "category": "文科", "batch": "本科一批", "min_score": 551, "max_score": 551, "note": ""},
    {"province": "河南", "year": 2024, "category": "理科", "batch": "本科一批", "min_score": 560, "max_score": 560, "note": ""},
    {"province": "河南", "year": 2024, "category": "文科", "batch": "本科一批", "min_score": 532, "max_score": 532, "note": ""},

    # 四川（二本）
    {"province": "四川", "year": 2022, "category": "理科", "batch": "本科二批", "min_score": 501, "max_score": 501, "note": ""},
    {"province": "四川", "year": 2023, "category": "理科", "batch": "本科二批", "min_score": 509, "max_score": 509, "note": ""},
    {"province": "四川", "year": 2024, "category": "理科", "batch": "本科二批", "min_score": 537, "max_score": 537, "note": ""},

    # 云南（二本）
    {"province": "云南", "year": 2022, "category": "理科", "batch": "本科二批", "min_score": 506, "max_score": 506, "note": ""},
    {"province": "云南", "year": 2022, "category": "文科", "batch": "本科二批", "min_score": 562, "max_score": 562, "note": ""},
    {"province": "云南", "year": 2023, "category": "理科", "batch": "本科二批", "min_score": 492, "max_score": 492, "note": ""},
    {"province": "云南", "year": 2023, "category": "文科", "batch": "本科二批", "min_score": 523, "max_score": 523, "note": ""},
    {"province": "云南", "year": 2024, "category": "理科", "batch": "本科二批", "min_score": 518, "max_score": 518, "note": ""},
    {"province": "云南", "year": 2024, "category": "文科", "batch": "本科二批", "min_score": 542, "max_score": 542, "note": ""},

    # 山西
    {"province": "山西", "year": 2022, "category": "理科", "batch": "本科二批B", "min_score": 432, "max_score": 432, "note": ""},
    {"province": "山西", "year": 2023, "category": "理科", "batch": "本科二批B", "min_score": 431, "max_score": 431, "note": ""},
    {"province": "山西", "year": 2024, "category": "理科", "batch": "本科二批A", "min_score": 500, "max_score": 500, "note": ""},
    {"province": "山西", "year": 2024, "category": "理科", "batch": "本科二批B", "min_score": 444, "max_score": 444, "note": ""},
    {"province": "山西", "year": 2024, "category": "文科", "batch": "本科二批B", "min_score": 499, "max_score": 499, "note": ""},

    # 内蒙古（二本）
    {"province": "内蒙古", "year": 2022, "category": "理科", "batch": "本科二批", "min_score": 427, "max_score": 427, "note": ""},
    {"province": "内蒙古", "year": 2023, "category": "理科", "batch": "本科二批", "min_score": 449, "max_score": 449, "note": ""},
    {"province": "内蒙古", "year": 2024, "category": "理科", "batch": "本科二批", "min_score": 458, "max_score": 458, "note": ""},
    {"province": "内蒙古", "year": 2024, "category": "文科", "batch": "本科二批", "min_score": 475, "max_score": 475, "note": ""},

    # 西部其余
    {"province": "陕西", "year": 2024, "category": "理科", "batch": "本科二批", "min_score": 475, "max_score": 475, "note": ""},
    {"province": "新疆", "year": 2024, "category": "理科", "batch": "本科二批", "min_score": 372, "max_score": 372, "note": ""},

    # 天津（专业组）
    {"province": "天津", "year": 2024, "category": "综合", "batch": "01组", "min_score": 548, "max_score": 548, "note": ""},
    {"province": "天津", "year": 2024, "category": "综合", "batch": "02组", "min_score": 518, "max_score": 518, "note": ""},
    {"province": "天津", "year": 2024, "category": "综合", "batch": "03组", "min_score": 562, "max_score": 562, "note": ""},

    # 山东
    {"province": "山东", "year": 2024, "category": "综合", "batch": "普通类一段", "min_score": 517, "max_score": 517, "note": ""},
    {"province": "山东", "year": 2024, "category": "综合", "batch": "中外合作", "min_score": 474, "max_score": 474, "note": "中外合作办学"},

    # 新高考 3+1+2
    {"province": "河北", "year": 2024, "category": "物理类", "batch": "本科批", "min_score": 535, "max_score": 535, "note": ""},
    {"province": "河北", "year": 2024, "category": "历史类", "batch": "本科批", "min_score": 535, "max_score": 535, "note": ""},
    {"province": "辽宁", "year": 2024, "category": "物理类", "batch": "本科批", "min_score": 521, "max_score": 521, "note": ""},
    {"province": "吉林", "year": 2024, "category": "物理类", "batch": "本科批", "min_score": 530, "max_score": 530, "note": ""},
    {"province": "吉林", "year": 2024, "category": "历史类", "batch": "本科批", "min_score": 541, "max_score": 541, "note": ""},
    {"province": "黑龙江", "year": 2024, "category": "物理类", "batch": "本科批", "min_score": 507, "max_score": 507, "note": ""},
    {"province": "黑龙江", "year": 2024, "category": "历史类", "batch": "本科批", "min_score": 479, "max_score": 479, "note": ""},
    {"province": "江苏", "year": 2024, "category": "物理类", "batch": "本科批", "min_score": 543, "max_score": 543, "note": ""},
    {"province": "江苏", "year": 2024, "category": "历史类", "batch": "本科批", "min_score": 539, "max_score": 539, "note": ""},
    {"province": "安徽", "year": 2024, "category": "物理类", "batch": "本科批", "min_score": 565, "max_score": 565, "note": ""},
    {"province": "安徽", "year": 2024, "category": "历史类", "batch": "本科批", "min_score": 546, "max_score": 546, "note": ""},
    {"province": "福建", "year": 2024, "category": "物理类", "batch": "本科批", "min_score": 549, "max_score": 549, "note": ""},
    {"province": "贵州", "year": 2024, "category": "物理类", "batch": "本科批", "min_score": 477, "max_score": 477, "note": ""},
    {"province": "贵州", "year": 2024, "category": "历史类", "batch": "本科批", "min_score": 500, "max_score": 500, "note": ""},
    {"province": "广东", "year": 2024, "category": "物理类", "batch": "本科批", "min_score": 538, "max_score": 538, "note": ""},
    {"province": "广东", "year": 2024, "category": "历史类", "batch": "本科批", "min_score": 515, "max_score": 515, "note": ""},

    # 专业组跨度的省份：min/max 是该省各专业组的最低分区间
    {"province": "湖北", "year": 2024, "category": "物理类", "batch": "各专业组", "min_score": 503, "max_score": 547, "note": "各专业组最低分区间"},
    {"province": "湖南", "year": 2024, "category": "物理类", "batch": "各专业组", "min_score": 493, "max_score": 528, "note": "各专业组最低分区间"},
    {"province": "湖南", "year": 2024, "category": "历史类", "batch": "各专业组", "min_score": 506, "max_score": 514, "note": "各专业组最低分区间"},
    {"province": "江西", "year": 2024, "category": "物理类", "batch": "本科批", "min_score": 539, "max_score": 539, "note": ""},
    {"province": "江西", "year": 2024, "category": "历史类", "batch": "本科批", "min_score": 536, "max_score": 558, "note": "各专业组最低分区间"},

    # 浙江 2026（用户提供，分专业见 MAJOR_RECORDS；这里只记院校最低/最高）
    {"province": "浙江", "year": 2026, "category": "综合", "batch": "平行录取一段", "min_score": 575, "max_score": 598, "note": "分专业最低分区间，明细见专业数据"},
]

# 分专业数据：目前只收录 2024 年浙江省内（学校招生规模最大、公开数据最全的一年）。
# 其它省份/年份要么官方只公布院校最低分，要么第三方汇总不全，未收录。
# rank 是最低位次，来源同一批汇总页。
MAJOR_RECORDS = [
    {"province": "浙江", "year": 2024, "category": "综合", "batch": "平行录取一段", "major": "汉语言文学", "min_score": 598, "max_score": 598, "rank": 55561, "note": ""},
    {"province": "浙江", "year": 2024, "category": "综合", "batch": "平行录取一段", "major": "城乡规划", "min_score": 588, "max_score": 588, "rank": 66699, "note": ""},
    {"province": "浙江", "year": 2024, "category": "综合", "batch": "平行录取一段", "major": "国际经济与贸易（全英文授课班）", "min_score": 588, "max_score": 588, "rank": 66603, "note": "全英文授课"},
    {"province": "浙江", "year": 2024, "category": "综合", "batch": "平行录取一段", "major": "建筑学", "min_score": 587, "max_score": 587, "rank": 67609, "note": ""},
    {"province": "浙江", "year": 2024, "category": "综合", "batch": "平行录取一段", "major": "英语", "min_score": 587, "max_score": 587, "rank": 68310, "note": ""},
    {"province": "浙江", "year": 2024, "category": "综合", "batch": "平行录取一段", "major": "工商管理类", "min_score": 586, "max_score": 586, "rank": 68663, "note": "大类招生"},
    {"province": "浙江", "year": 2024, "category": "综合", "batch": "平行录取一段", "major": "经济与贸易类", "min_score": 586, "max_score": 586, "rank": 68799, "note": "大类招生"},
    {"province": "浙江", "year": 2024, "category": "综合", "batch": "平行录取一段", "major": "国际商务（全英文授课班）", "min_score": 585, "max_score": 585, "rank": 70376, "note": "全英文授课"},
    {"province": "浙江", "year": 2024, "category": "综合", "batch": "平行录取一段", "major": "经济学（中美合作办学）", "min_score": 585, "max_score": 585, "rank": 70633, "note": "中外合作"},
    {"province": "浙江", "year": 2024, "category": "综合", "batch": "平行录取一段", "major": "计算机类（中德联合培养）", "min_score": 579, "max_score": 579, "rank": 76602, "note": "中德联合培养"},
    {"province": "浙江", "year": 2024, "category": "综合", "batch": "平行录取一段", "major": "计算机科学与技术", "min_score": 578, "max_score": 578, "rank": 78030, "note": ""},
    {"province": "浙江", "year": 2024, "category": "综合", "batch": "平行录取一段", "major": "电气工程及其自动化", "min_score": 577, "max_score": 577, "rank": 79352, "note": ""},
    {"province": "浙江", "year": 2024, "category": "综合", "batch": "平行录取一段", "major": "软件工程", "min_score": 574, "max_score": 574, "rank": 82654, "note": ""},
    {"province": "浙江", "year": 2024, "category": "综合", "batch": "平行录取一段", "major": "电子信息工程", "min_score": 574, "max_score": 574, "rank": 82507, "note": ""},
    {"province": "浙江", "year": 2024, "category": "综合", "batch": "平行录取一段", "major": "机械设计制造及其自动化", "min_score": 574, "max_score": 574, "rank": 82224, "note": ""},
    {"province": "浙江", "year": 2024, "category": "综合", "batch": "平行录取一段", "major": "数据科学与大数据技术", "min_score": 573, "max_score": 573, "rank": 83582, "note": ""},
    {"province": "浙江", "year": 2024, "category": "综合", "batch": "平行录取一段", "major": "自动化", "min_score": 572, "max_score": 572, "rank": 85020, "note": ""},
    {"province": "浙江", "year": 2024, "category": "综合", "batch": "平行录取一段", "major": "信息与计算科学（中德联合培养）", "min_score": 572, "max_score": 572, "rank": 84713, "note": "中德联合培养"},
    {"province": "浙江", "year": 2024, "category": "综合", "batch": "平行录取一段", "major": "人工智能", "min_score": 571, "max_score": 571, "rank": 85935, "note": ""},
    {"province": "浙江", "year": 2024, "category": "综合", "batch": "平行录取一段", "major": "数字媒体技术", "min_score": 571, "max_score": 571, "rank": 86058, "note": ""},
    {"province": "浙江", "year": 2024, "category": "综合", "batch": "平行录取一段", "major": "通信工程", "min_score": 570, "max_score": 570, "rank": 87019, "note": ""},
    {"province": "浙江", "year": 2024, "category": "综合", "batch": "平行录取一段", "major": "信息管理与信息系统", "min_score": 570, "max_score": 570, "rank": 87609, "note": ""},
    {"province": "浙江", "year": 2024, "category": "综合", "batch": "平行录取一段", "major": "食品科学与工程", "min_score": 570, "max_score": 570, "rank": 86986, "note": ""},
    {"province": "浙江", "year": 2024, "category": "综合", "batch": "平行录取一段", "major": "机器人工程", "min_score": 569, "max_score": 569, "rank": 88608, "note": ""},
    {"province": "浙江", "year": 2024, "category": "综合", "batch": "平行录取一段", "major": "车辆工程", "min_score": 568, "max_score": 568, "rank": 89599, "note": ""},
    {"province": "浙江", "year": 2024, "category": "综合", "batch": "平行录取一段", "major": "智能制造工程", "min_score": 568, "max_score": 568, "rank": 89393, "note": ""},
    {"province": "浙江", "year": 2024, "category": "综合", "batch": "平行录取一段", "major": "工程造价", "min_score": 567, "max_score": 567, "rank": 90201, "note": ""},
    {"province": "浙江", "year": 2024, "category": "综合", "batch": "平行录取一段", "major": "建筑电气与智能化", "min_score": 567, "max_score": 567, "rank": 90474, "note": ""},
    {"province": "浙江", "year": 2024, "category": "综合", "batch": "平行录取一段", "major": "电气类（中德联合培养）", "min_score": 567, "max_score": 567, "rank": 91036, "note": "中德联合培养"},
    {"province": "浙江", "year": 2024, "category": "综合", "batch": "平行录取一段", "major": "信息与计算科学", "min_score": 566, "max_score": 566, "rank": 91593, "note": ""},
    {"province": "浙江", "year": 2024, "category": "综合", "batch": "平行录取一段", "major": "化学工程与工艺", "min_score": 564, "max_score": 564, "rank": 93839, "note": ""},
    {"province": "浙江", "year": 2024, "category": "综合", "batch": "平行录取一段", "major": "能源与环境系统工程", "min_score": 564, "max_score": 564, "rank": 93862, "note": ""},
    {"province": "浙江", "year": 2024, "category": "综合", "batch": "平行录取一段", "major": "应用物理学", "min_score": 564, "max_score": 564, "rank": 94033, "note": ""},
    {"province": "浙江", "year": 2024, "category": "综合", "batch": "平行录取一段", "major": "制药工程", "min_score": 564, "max_score": 564, "rank": 94176, "note": ""},
    {"province": "浙江", "year": 2024, "category": "综合", "batch": "平行录取一段", "major": "工业设计", "min_score": 563, "max_score": 563, "rank": 94937, "note": ""},
    {"province": "浙江", "year": 2024, "category": "综合", "batch": "平行录取一段", "major": "机械类（中德联合培养）", "min_score": 563, "max_score": 563, "rank": 95160, "note": "中德联合培养"},
    {"province": "浙江", "year": 2024, "category": "综合", "batch": "平行录取一段", "major": "金融工程", "min_score": 563, "max_score": 563, "rank": 95658, "note": ""},
    {"province": "浙江", "year": 2024, "category": "综合", "batch": "平行录取一段", "major": "给排水科学与工程", "min_score": 562, "max_score": 562, "rank": 96402, "note": ""},
    {"province": "浙江", "year": 2024, "category": "综合", "batch": "平行录取一段", "major": "土木工程", "min_score": 561, "max_score": 561, "rank": 97759, "note": ""},
]
