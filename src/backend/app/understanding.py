"""Request facts and task form, separate from retrieval-query rewriting."""
import re

from .function_tools import TOPICS
from .plan_limits import mentions_equipment


_BODY = r"胸肌|胸部|胸|背部?|肩部?|腿部?|上肢|下肢|核心|腹肌|臀腿|全身|手臂|二头肌|三头肌"


def training_focus(text):
    """A dated instruction like 今天练背, distinct from a question or past session."""
    match = re.match(
        rf"^\s*我?(?:今天|今晚|明早|明天|这次|下一次|下次)(?:就|只|要)?练(?:习|一下)?({_BODY})(?=[，,。！!\n]|$)", text)
    if match and not re.search(r"请问|怎么|如何|吗|为什么|[?？]|已经|练完|练了", text):
        return match[1]
    return None


def finished_focus(text):
    return bool(re.search(rf"^(?:我)?(?:今天|刚才|昨天|刚刚|今晚)(?:已经|刚)?练完(?:了)?(?:{_BODY})(?:了|[。！!]|$)", text))


def declines_plan(text):
    # Negating an exercise (e.g. 不用哑铃的训练计划) is not a refusal to plan.
    return bool(re.search(
        r"(?:不需要|不用|不要|不想|无需|不必|别)(?:你|再|先|要|为我|帮我|给我)*"
        r"(?:(?:生成|制定|制订|安排|拟定|做|出|列|排)[^，。；,;！？!?]{0,16})?"
        r"(?:训练计划|计划|课表|训练安排|排课)|(?:不用|不要|别)(?:给我|帮我)?安排训练(?:了|[，,。！!]|$)", text))


def only_learning(text):
    # A factual question about a condition must never grant permission to use it.
    # Polite requests such as “能帮我把训练改成20分钟吗” still ask for a draft.
    if (mentions_equipment(text) or re.search(r"球场|球馆|场地|搭档|球友|分钟|小时|一刻钟|时间", text)):
        if (not asks_for_plan(text) and not asks_for_revision(text)
                and not re.search(r"安排|制定|拟定|排课|定个计划|请帮我|请给我", text)
                and re.search(r"吗[。?？]?$|怎么办|有什么|哪里有|什么用|是否|讲(?:解|讲|一下)|解释|介绍|如何|[?？]$", text)):
            return True
    return bool(re.search(rf"练(?:{_BODY})[，,]?(?:怎么|如何|有什么技巧)|"
                          r"(?:这是|那是|是不是).{0,10}(?:安排|计划|课表|草稿)吗|"
                          r"(?:只(?:想|要|是想)?|仅(?:想|需)?)(?:了解|学|听|讲|问|解释|咨询|知道)|"
                          r"(?:解释|讲解|为什么|说明).{0,8}(?:训练计划|计划里|计划中|计划要|计划需要)|"
                          r"(?:训练计划|健身计划|课表|训练方案|计划里|计划中)[^，。；,;！？!?]{0,18}(?:是什么|什么意思|包含什么|有什么用|为什么)|"
                          r"(?:怎么|如何|怎样)(?:给自己|自己|才能)?(?:制定|制订)[^，。；,;！？!?]{0,18}计划", text))


def asks_for_plan(text):
    return bool(re.search(
        r"(?:独自|一个人|自己|单人)(?:能|能否|可以|适合)练(?:些|点)?什么|"
        r"(?:给我|我(?:想)?要|想要|来|求)(?:一?[份个套张节]|一个)?[^，。；,;！？!?]{0,12}"
        r"(?:训练计划|健身计划|复健计划|复训计划|恢复训练计划|训练方案|训练课表|一份计划|一套计划)", text))


def asks_for_revision(text):
    return bool(re.search(
        r"调整|重排|改一下|更改计划|取消.*(?:训练|部分|项目)|"
        r"(?:下次|下回|明天|这次).{0,12}(?:不练|别练|不要练|换练|换上肢|换下肢)|"
        r"(?:下次|下一次|时间|时长|器[材械]|计划|训练|动作|练习|搭档|场地).{0,10}(?:改成|改为|换成|换掉|替换|少安排|多安排)|"
        r"(?:改成|改为|换成|换掉|替换掉|缩短到|延长到).{0,12}(?:器材|动作|练习|上肢|下肢|分钟|场地|内容|训练)", text))


def returning_to_training(message):
    """A return to practice is a goal, never a medical clearance."""
    return any(not re.search(r"(?:不想|不打算|不要|不需要|不用|不做|别|停止|取消)(?:再)?\s*$",
                             message[max(0, m.start() - 10):m.start()])
               for m in re.finditer(r"复健|复训|恢复(?:性)?(?:健身|训练|锻炼|运动)|重返(?:训练|健身房)|"
                                    r"(?:逐步|慢慢|循序渐进地?)恢复|(?:停练|停训|没练).{0,18}恢复", message))


def understand_request(message, sport=None, previous=None):
    topics = TOPICS.get(sport, tuple(term for values in TOPICS.values() for term in values))
    def positive(term):
        return any(not re.search(r'(?:不想|不要|不用|不练|不做|别练|避免|去掉|取消)(?:再|做|练|练习)?\s*$', message[max(0, match.start()-10):match.start()])
                   for match in re.finditer(re.escape(term), message))
    focus = training_focus(message) if sport in (None, "fitness") else None
    topic = focus or next((term for term in sorted(topics, key=len, reverse=True) if term in message and positive(term)
                                  and not (term.endswith('卧推') and term + '凳' in message
                                           and term not in message.replace('卧推凳', ''))), None)
    if not topic:
        for pattern in (r'(?:想|希望)(?:要)?(?:练习|练|学习|学)\s*([^，,。！？!?；;\n]{1,24})',
                        r'^([^，,。！？!?；;\n]{1,24}?)(?:怎么|如何|怎样)(?:练|学|做)',
                        r'(?:怎么|如何|怎样)(?:练习|练|学习|学)([^，,。！？!?；;\n]{1,20})'):
            match = re.search(pattern, message)
            if not match:
                continue
            candidate = re.split(r'怎么|如何|怎样', match[1])[0].strip()
            if candidate and not re.search(r'今天|明天|应该|一下|一会|什么|训练计划|安排|分钟|小时|一刻钟|^我|^得|^(?:运动|健身|羽毛球|篮球)$', candidate) and positive(candidate):
                topic = candidate
                break
    inherited = False
    short_followup = re.fullmatch(
        r'\s*(?:先)?(?:讲(?:解)?(?:一下)?(?:动作|发力|方法)|学(?:习)?动作|了解动作|动作讲解|安排一次(?:训练)?|做个计划|安排训练|制定计划)[。！!\s]*', message)
    return_plan = (sport == "fitness" and returning_to_training(message)
                   and re.search(r"计划|安排|制定|课表", message)
                   and not re.search(r"重新开始|换个|换练|另做|不练|别练|不做|不要|不想|饮食|食谱|配餐", message))
    if (not topic and previous and previous.get('topic') and previous.get("sport", sport) == sport
            and (short_followup or (return_plan and previous["topic"] in topics
                                    and previous.get("task") in ("knowledge", "clarify")))):
        topic, inherited = previous['topic'], True
    refuses = declines_plan(message) or only_learning(message)
    explicit_plan = (focus or asks_for_plan(message) or re.search(r'安排|制定|计划|排课|训练一|练习一|开始训练', message)) and not refuses
    learning = bool(re.search(r'怎么|如何|怎样|讲|动作|发力|要领|技巧|错误|区别|是什么|方法|哪一?(?:个|只|边|种|步)', message))
    task = 'plan' if explicit_plan else 'knowledge' if refuses or (topic and learning) else 'clarify' if topic and re.search(r'想|学|练|提高|提升', message) else None
    span = None
    if topic and not inherited:
        start = message.index(topic)
        span = {'start': start, 'end': start + len(topic), 'text': topic}
    return {'topic': topic, 'goal': '练习' + topic if topic else None, 'task': task,
            'source': 'previous_turn' if inherited else 'user_message', 'source_span': span,
            'sport': sport, 'unresolved': ['task_form'] if task == 'clarify' else []}


def clarification(frame):
    return f"你想练的是{frame['topic']}。你希望先了解动作和练习方法，还是安排一次专项训练？"
