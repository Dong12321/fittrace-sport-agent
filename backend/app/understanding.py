"""Request facts and task form, separate from retrieval-query rewriting."""
import re

from .function_tools import TOPICS


def understand_request(message, sport=None, previous=None):
    topics = TOPICS.get(sport, tuple(term for values in TOPICS.values() for term in values))
    def positive(term):
        return any(not re.search(r'(?:不想|不要|不用|不练|不做|别练|避免|去掉|取消)(?:再|做|练|练习)?\s*$', message[max(0, match.start()-10):match.start()])
                   for match in re.finditer(re.escape(term), message))
    topic = next((term for term in sorted(topics, key=len, reverse=True) if term in message and positive(term)), None)
    if not topic:
        for pattern in (r'(?:想|希望)(?:要)?(?:练习|练|学习|学)\s*([^，,。！？!?；;\n]{1,24})',
                        r'^([^，,。！？!?；;\n]{1,24}?)(?:怎么|如何|怎样)(?:练|学|做)',
                        r'(?:怎么|如何|怎样)(?:练习|练|学习|学)([^，,。！？!?；;\n]{1,20})'):
            match = re.search(pattern, message)
            if not match:
                continue
            candidate = re.split(r'怎么|如何|怎样', match[1])[0].strip()
            if candidate and not re.search(r'今天|明天|应该|一下|一会|什么|训练计划|安排|^我|^(?:运动|健身|羽毛球|篮球)$', candidate) and positive(candidate):
                topic = candidate
                break
    inherited = False
    if not topic and previous and previous.get('topic') and re.fullmatch(
        r'\s*(?:先)?(?:讲(?:解)?(?:一下)?(?:动作|发力|方法)|学(?:习)?动作|了解动作|动作讲解|安排一次(?:训练)?|做个计划|安排训练|制定计划)[。！!\s]*', message
    ):
        topic, inherited = previous['topic'], True
    refuses = bool(re.search(r'(?:不需要|不用|不要|不想|无需)(?:生成|制定|安排)?(?:训练)?计划', message))
    explicit_plan = bool(re.search(r'安排|制定|计划|训练一|练习一|开始训练', message)) and not refuses
    learning = bool(re.search(r'怎么|如何|怎样|讲|动作|发力|要领|技巧|错误|区别|是什么|方法|哪一?(?:个|只|边|种|步)', message))
    task = 'plan' if explicit_plan else 'knowledge' if topic and (learning or refuses) else 'clarify' if topic and re.search(r'想|学|练|提高|提升', message) else None
    span = None
    if topic and not inherited:
        start = message.index(topic)
        span = {'start': start, 'end': start + len(topic), 'text': topic}
    return {'topic': topic, 'goal': '练习' + topic if topic else None, 'task': task,
            'source': 'previous_turn' if inherited else 'user_message', 'source_span': span,
            'sport': sport, 'unresolved': ['task_form'] if task == 'clarify' else []}


def clarification(frame):
    return f"你想练的是{frame['topic']}。你希望先了解动作和练习方法，还是安排一次专项训练？"
