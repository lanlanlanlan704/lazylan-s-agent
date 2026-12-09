"""继续用户已创建的汇报会话，用现有对话能力层逐轮提问、调用真实模型并保存。

不登录、不创建账号、不预填回答、不改写摘要。会话ID由命令行显式传入。
"""
import asyncio
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.agent import memory
from app.agent.chat import service, store
from app.database import database_url

QUESTIONS = [
    "摘要表里的summarized_turns和summarized_until_id分别表示什么？记录ID为什么不能直接当成对话轮数？请给我一段100字以内的汇报解释。",
    "摘要不是靠关键词硬编码提取。已有提示词要求保留目标、事实、限制条件、决定和未完成事项，删除寒暄和重复。请以准备项目汇报为例，说明保留什么、删去什么，控制在100字。",
    "如果旧对话有后面修正的信息，合并摘要时以后面的信息为准。请说明这条规则为什么重要，给一个任务安排变更的例子，不要实际修改我的安排。",
    "如果调用模型生成摘要失败，系统保留旧摘要和处理游标，把尚未摘要的内容作为过渡原文带入。请帮我用三句话解释这个兜底过程。",
    "有人问为什么不把全部历史一直发给模型，我该如何回答？请从输入长度、响应耗时和早期信息保留三个方面解释，不编造节省比例，100字左右。",
    "继续准备答辩问答：FastAPI路由、业务service、数据库store三层，在收到一条聊天请求时分别做什么？用三句话说明，不要回顾汇报开头的安排。",
    "我以前不懂async和await。请结合等待模型返回文字这个场景，解释它们为什么适合后端处理，控制在100字以内。",
    "前端通过SSE分段接收模型文字。我怎么用大白话解释这和等完整答案后一次性显示的区别？三句话即可。",
    "要证明摘要生效，只看AI答对早期问题还不够。请列出另外两种实际证据：摘要表记录，以及该轮发给模型的input里存在摘要、最近原文没有旧问题。不要虚构查询结果。",
    "调整一下本次汇报安排：总时长改为8分钟。请只确认新的时长，不重复最初的题目和其他安排；这是当前任务的临时修改，不要调用记忆工具。",
    "汇报结构也改为四部分：实际问题、实现原理、运行证据、现存限制。请给四部分各分配一个时长，加起来符合现在确定的总时长，每部分一句话。",
    "摘要和最近10轮原文之间，如果还有不足10轮的未处理内容，系统会临时带入这部分原文。请解释这样做如何避免内容断档，80字以内。",
    "老师可能问同一句信息出现很多次会怎样。请解释摘要模型可以合并重复表达，但这不等于已经实现了严格的语义去重算法。请帮我组织两句准确的回答。",
    "老师可能问摘要会不会漏掉细节。我想如实说明：摘要有压缩损失，因此原始聊天仍完整保留，重要结论需要核对。请帮我写一段简短回答，不夸大准确率。",
    "最后准备演示前的检查说明：当前系统应该已有摘要记录，还是应该还没有？请按已完成轮数和我们讨论的触发条件推理，不能声称你已查询后台数据库。",
    "请回顾我们最开始确定的汇报题目，并按后来调整后的总时长和四部分结构，整理一份可直接向导师讲的提纲。不要让我重新提供最初题目，不编造功能进度，控制在250字左右。",
]


async def main(session_id):
    url = database_url()
    assert url.startswith("sqlite:///"), "仅支持当前本地数据库"
    with sqlite3.connect(url.removeprefix("sqlite:///")) as db:
        db.row_factory = sqlite3.Row
        user = db.execute(
            "SELECT u.user_id,u.username,u.role FROM users u JOIN agent_sessions s ON s.user_id=u.user_id WHERE s.session_id=?", (session_id,)
        ).fetchone()
        assert user, "会话及所属账号不存在"
        user = dict(user)
        rows = db.execute("SELECT user_message,output FROM agent_chat_records WHERE session_id=? ORDER BY id", (session_id,)).fetchall()
    assert user["user_id"] == "u-012", "与已确认的当前登录用户不符，停止"
    assert len(rows) >= 5 and "长对话中的会话摘要" in rows[0]["user_message"], "不是已确认的汇报会话"
    assert all(row["output"] for row in rows), "存在尚未完成的请求，停止"
    assert len(rows) <= 21, "会话已继续，请勿覆盖或重复发送"
    start = len(rows)
    store.update_session(session_id, title="汇报准备｜会话长期摘要", pinned=True)
    for number in range(start + 1, 22):
        question = QUESTIONS[number - 6]
        print(f"第{number}轮提问：{question}", flush=True)
        turn = await service.prepare_turn(user, question, session_id, allow_search=False)
        answer = "".join([piece async for piece in service.stream_answer(turn)])
        assert answer.strip(), f"第{number}轮没有返回内容，停止"
        service.save_answer(turn, answer)
        print(f"第{number}轮完成，回答{len(answer)}字。", flush=True)
        if number == 20:
            assert memory.get_summary(user["user_id"], session_id) is None, "触发时机与预期不符"
    summary = memory.get_summary(user["user_id"], session_id)
    assert summary and summary["summarized_turns"] == 10, "第21轮没有成功生成前10轮摘要"
    assert "长对话中的会话摘要" in summary["summary"], "摘要未保留最初题目"
    print("实际数据库摘要：" + json.dumps(summary, ensure_ascii=False), flush=True)
    print("完成：21轮真实问答，首次摘要10轮，会话已重命名并置顶。", flush=True)


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1]))
