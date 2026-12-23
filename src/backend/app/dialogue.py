"""Separate ordinary conversation from requests to run a coaching tool."""
import re

from .threads import recent_pairs
from .function_tools import requested_actions

META = re.compile(
    r"多(?:来|写|说|讲|打|输出|回复)(?:点|些|一[些点])|"
    r"流式|逐字|打字机|生成速度|输出速度|回答速度|测试(?:一下|下)?(?:你|对话|输出)|"
    r"(?:输出|回答|回复|写|多说|多讲|多打|发一).{0,12}(?:多点|多些|多一点|多一些|多.{0,3}字|长[点一些文篇]|字数|\d+个?字|一段|点字|些字)|"
    r"(?:展开|详细|继续|具体|简单|简短|详细点)(?:一下|点|一点|些|地)?(?:讲|说|写|聊|解释|回答|介绍)|"
    r"换个说法|说人话|再说一遍|用.{0,6}(?:表格|列表|大白话|markdown)|你(?:能|可以|会)做(?:什么|啥)|你是谁", re.I)
DIRECTION = re.compile(r"没(?:有)?(?:什么|啥|明确的?|具体的?)?(?:方向|目标)|不知道从哪(?:里|儿)?开始")
STORY = re.compile(r"(?:说|讲|写|听|来|编).{0,8}(?:故事|段子|笑话|小诗|童话)")
FEELING = re.compile(r"不想训练|鼓励|安慰|心情|没(?:什么)?动力|提不起劲|不想动|没精神|累了|好累|有点累|很累|焦虑|压力好?大|坚持不下去|很烦|烦躁|纠结|迷茫|不想练|不想运动|陪我聊")
REFERENCE = re.compile(r"^.{0,8}(?:继续|再来点|多写点|再详细|详细点|举个例子|然后呢|为什么呢|还有呢|然后呐|接着说|换个例子|再说点|说具体点)|刚才.{0,6}(?:回答|说了|聊了)|之前.{0,8}(?:聊|说过)|最开始|第一句|第一个问题")
DOMAIN = re.compile(r"健身|训练|复训|练|运动|动作|比赛|肌肉|饮食|营养|热量|蛋白|吃|球|拍|体重|器材|杠铃|哑铃|搭档|场地|打卡|记录|档案|计划|草稿|配餐|趋势|卧推|深蹲|硬拉|减脂|减肥|增肌|伤病|视频|新手|有氧|力量|跑步|卡路里|肌群|拉伸|步法|复盘|负重")
REQUEST = re.compile(r"趋势|训练数据|评分|成绩|记录|档案|上次练|(?:帮我|给我|麻烦|请).{0,10}(?:排课|安排|制定|订计划|修改|记录|打卡|设计)|(?:训练|饮食)计划|一日三餐|明天练什么|打卡|复盘训练|进步了|有没有进步")


CONCEPT = re.compile(
    r"(?:训练|运动|锻炼|饮食|健身|配餐|计划|方案).{0,20}(?:有(?:什么|何)区别|怎么区分|有用吗|有什么用|是什么意思|有什么不同|通常怎么|一般怎么|怎么制定)|"
    r"(?:怎么|如何|怎样)(?:科学地?|合理地?|自己)?(?:安排|制定|制订|设计).{0,12}(?:计划|训练|运动|饮食)|"
    r"(?:解释|介绍|讲讲|说说).{0,8}(?:训练计划|饮食计划|训练方案|饮食方案)")
PLAN_VERB = re.compile(r"(?:给我|为我|我需要|我想要|我要|想要|来[个份一]|做[一份个套]|安排|拟[定好个]|准备|制订|制定|生成|出一份|设计|推荐)")
TRAINING_OBJECT = re.compile(r"(?:训练|锻炼|健身|练习|复训|复健|运动)(?:安排|计划|方案|课表)")
PAIRED = re.compile(r"(?:训练|锻炼|健身|运动)(?:计划|方案)?[和及与、+＋](?:饮食|三餐|配餐)(?:计划|方案)?|"
                    r"(?:饮食|三餐|配餐)(?:计划|方案)?[和及与、+＋](?:训练|锻炼|健身|运动)(?:计划|方案)?")


def plan_language(text, turn):
    """Treat coordinated objects as one request, while distinguishing questions about plans."""
    if (turn["denied"] or turn["no_plan"] or turn["no_meal"] or CONCEPT.search(text)
            or re.search(r"不想|取消|不要|不需要|不用|不必|不做|别给|如何|是什么|为什么|看看|查询|之前的|上次的|评价|检查|当前|已有|生效|介绍|聊聊|解释|展示|说说|查看|分析", text)):
        return
    if "current_plan" in turn["reads"] or not PLAN_VERB.search(text):
        return
    paired = PAIRED.search(text)
    if paired or TRAINING_OBJECT.search(text):
        turn.update(training=True, implicit_plan=True)
        if paired or turn["full_diet"]:
            turn.update(parallel_nutrition=True, full_diet=True)


def is_dialogue(text, turn, rule, preview, shortcut, frame):
    """A vague similarity score alone may not start a workflow or read private data."""
    if shortcut or turn["denied"] or (rule and rule.primary_intent in {"safety", "cancel_draft", "training_record"}):
        return False
    # "这周表现" and "最近变化" alone are weak signals. A named everyday
    # topic takes priority unless there is also a sport or personal data request.
    if (turn["trend_query"] and not turn["reads"] and not preview and not DOMAIN.search(text)
            and not REQUEST.search(text) and re.search(r"心情|情绪|工作|学习|生活|上班|上学|考试|项目|聊天", text)):
        return True
    if re.fullmatch(r"你(?:自己|平时)?(?:会|能|可以|会不会)打(?:羽毛球|篮球|球)(?:吗|嘛|么|不)?[？?！!。 ]*", text):
        return True
    if (CONCEPT.search(text) and not re.search(
            r"(?:再|并|然后|同时|还要).{0,8}(?:安排|制定|给我|帮我)|(?:查|看).{0,8}(?:档案|记录|趋势)|帮我(?:做|定|制定|安排)|(?:我的|这份|现在的|当前的)(?:训练)?计划", text)):
        return True
    # "只有一个问题" is not a time change. "上次聊了什么" refers to
    # conversation memory, not to the training log. Explicit mixed requests stay intact.
    if re.search(r"上次聊|上回聊|刚才聊|之前聊|前面聊|你还记得|说的第.{0,2}句|聊过|之前的对话", text) and not re.search(
            r"记录一下|帮我.{0,5}(?:训练|制定|调整|复盘)|打卡|查.{0,6}(?:记录|趋势)", text):
        return True
    if re.search(r"你(?:自己|平时|最|都|一般|个人)?(?:喜欢|爱|讨厌|会吃|是谁|能做|是怎么|会做|会不会|可以做)", text) and not REQUEST.search(text):
        return True
    if (not turn["reads"] and not turn["meal"] and not turn["trend_query"] and not turn["full_diet"]
            and not turn["trend"] and not turn["implicit_plan"]):
        if not turn["training"] and (not REQUEST.search(text) or turn["no_plan"]):
            if STORY.search(text) or DIRECTION.search(text) or FEELING.search(text):
                return True
        if (rule and rule.primary_intent in {"plan_create","plan_adjust"}
                and not turn["training"] and not frame.get("topic")
                and not re.search(r"计划|健身|运动|训练|锻炼|复训|分钟|小时|刻钟|搭档|场地|球馆|球场|器材|器械|哑铃|杠铃|次数|组数|(?:想|我要|帮我|今天|这次)练|练习|排课|一节课|徒手|调整强度", text)
                and not (preview or {}).get("resumed")):
            return True
        if re.search(r"陪我聊|聊聊|写.{0,6}(?:文章|一段|长文|故事)|长回复|随便说|只有.{0,4}(?:问题|疑问|想法)", text) and not REQUEST.search(text):
            return True
    if META.search(text) and not REQUEST.search(text) and not turn["training"] and not turn["meal"]:
        return True
    if any(turn[k] for k in ("training", "reads", "trend", "trend_query", "meal", "full_diet")):
        return False
    if preview or (rule and rule.primary_intent in {"plan_create", "plan_adjust"}):
        return False
    if REFERENCE.search(text):
        return True
    if frame.get("topic") or turn["teaching"] or DOMAIN.search(text):
        return False
    return not re.search(r"安排(?:一下|下)|开始训练|再来一套|照旧|照上回|这周练|上回|上次|搭配一餐|几组|几次|组数|负重", text)


def needs_answer(text, turn, decision):
    # A weak match for "效果" or "总结" must not read a personal score or start an intake.
    if (decision.primary_intent in {"safety", "training_record", "cancel_draft"}
            or turn["reads"] or turn["meal"] or turn["trend_query"] or requested_actions(text, None, "sport_qa")):
        return False
    if decision.primary_intent == "clarify" and not decision.capabilities:
        return True
    if any(turn[k] for k in ("training", "trend", "review", "full_diet")) or REQUEST.search(text):
        return False
    return bool(decision.primary_intent in {"plan_create", "plan_adjust", "progress_review"}
                or decision.capabilities or "progress_review" in decision.secondary_intents)


def payload(store, sport, mode, message, history):
    return {"answer_style": "dialogue", "intent": "sport_qa", "message": message,
            "history": recent_pairs(history), "earlier_turns": store.thread_digest(sport, mode, message),
            "evidence": []}


def example_answer(data):
    """Offline UI fixtures. Live replies come from the configured provider."""
    text = data["message"]
    history = data["history"]
    older = data["earlier_turns"]
    if older and older[-1].get("recalled"):
        return "你之前提到过「" + older[-1]["request"] + "」。"
    if re.search(r"最开始|第一句|第一个问题|之前.{0,8}聊", text):
        first = older[0]["request"] if older else history[0]["message"] if history else ""
        return f"这段对话里，你先提到的是「{first}」。" if first else "这段对话才刚开始，还没有更早的消息。"
    if META.search(text) and re.search(r"多|长|详细|一段|字数|测试|展开|表格|\d+字", text):
        return """可以，我用一段小故事演示长回答。你可以留意**第一段出现的时间**，再看看后面的标题和列表怎样接上来。

## 球场亮灯的时候

傍晚六点，球场旁的路灯刚亮。有人抱着球在长椅上等朋友，有人在场边系鞋带。最先打破安静的，是一颗滚到脚边的篮球。

我把球传回去，对方笑着说：“人还没到齐，要不要一起玩一会儿？”原本只想路过的我，放下了背包。

### 这段话可以怎么看

1. **先读开头**，看看第一句话有没有直接回应你的要求。
2. **扫一眼小标题**，试试能不能快速找到故事和说明的分界。
3. **再看表格**，在窄屏上也可以左右滑动查看较长的内容。

| 位置 | 可以观察的细节 |
| --- | --- |
| 开头 | 第一段能否先读 |
| 中间 | 列表有没有随内容逐条排好 |
| 结尾 | 回答完成后，排版是否保持稳定 |

> 球场上的那次传球，后来变成了每周五傍晚的约定。"""
    if re.search("流式|逐字|生成速度", text):
        return "网页支持**流式回答**。模型回答时，文字会逐步出现。需要核对的数据和计划草稿会等校验结束再展示。"
    if CONCEPT.search(text) and "饮食" in text and re.search(r"训练|锻炼|健身", text):
        return ("**训练计划**安排练什么、何时练和怎样调整。**饮食计划**关注每天吃什么，以及怎样搭配。\n\n"
                "比如你晚上去球场，前者会说明这次练习的重点，后者会考虑晚饭的时间与食材。两者可以配合，也可以单独讨论。")
    if STORY.search(text):
        return ("傍晚，一个小孩每天都去球场，坐在同一把长椅上。\n\n"
                "直到有天球滚到他脚边，他轻轻一传。场上的人喊道，‘接得好，明天还来吗？’\n\n"
                "第二天，长椅空了。他在场上。")
    if DIRECTION.search(text):
        return ("暂时没有明确目标也没关系。可以先想一件**最近让你觉得值得再做一次的事**。\n\n"
                "它吸引你的是过程、有同伴，还是完成后的感觉？从这里选一个方向就够了。")
    if FEELING.search(text):
        return "听起来你今天有点消耗。**先不用急着给自己加任务。**\n\n想聊聊是什么让你觉得累，还是想一起理一理今天的事？"
    if history and REFERENCE.search(text):
        return "刚才我们聊到「" + history[-1]["message"][:80] + "」。\n\n" + history[-1]["answer"][:420]
    if re.search("你好|嗨|哈喽|在吗|hello|hi|你是谁|你能|你会", text, re.I):
        return "你好，我是循练。可以聊聊最近的状态、解释一个动作，或者一起看看你的训练记录。"
    return "我在听。你提到「" + text[:80] + "」，最想先弄清哪一点？"
