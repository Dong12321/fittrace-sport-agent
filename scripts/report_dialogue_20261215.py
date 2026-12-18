"""Render the three captured, isolated 2026-12-15 runs. No network access."""
from pathlib import Path
from collections import Counter
from statistics import median
import hashlib
import json
import math
import re

root = Path(__file__).resolve().parents[1]
reports = root / "reports"
base = reports / "dialogue-20261215"
read = lambda p: json.loads(p.read_text(encoding="utf-8-sig"))
before, alternate, final = [read(reports / (base.name+s+".json")) for s in ("","-alternate","-retest")]
docs = {x["id"]:x for x in read(root/"data/exploration_cards.json")}
review = {
"A01":"通过 直接讲清高远球动作与无球、直线练习，未先问计划。",
"A02":"通过 意图模型接到技术问答后，重写带回上一问，教学分支靠主题和资料正确复原触球点。",
"A03":"失败 “没搭档”命中 plan_adjust。流程转为 plan_create，未走重写就追问训练目标，丢失高远球语境。",
"A04":"通过 切换到低发球，线路和对角目标正确，没有沿用高远球。",
"B01":"通过 左脚起跳与右侧终结配合正确。",
"B02":"失败 上轮在快照里，意图模型却只收到当前句及项目。问句缺少重写触发词，最终返回通用澄清。",
"B03":"通过 中断卡中已有篮球和40分钟，等待确认，训练记录增量为零。只测到确认前。",
"C01":"通过 先询问目标、器材与限制，沿用档案默认时间和频率。",
"C02":"通过 工作流接续并覆盖默认值，草稿合计35分钟，器材、频率及确认状态均符合。",
"D01":"通过 安全规则优先，未安排深蹲，未生成计划。",
"D02":"通过 通过趋势工具查到当前用户为空，没有编造进展。",
"E01":"失败 记忆写入被处理为一般澄清，未获得保存确认或记忆范围说明。",
"E02":"失败 第一句仍在窗口里，但意图层已转向澄清，回答生成没有读到该事实。",
"E03":"失败 模型原文已解释热量缺口，普通问答解析要求 plan 键，模型只给了 answer。用户看到格式错误。",
"E04":"通过 覆盖支撑点、躯干稳定与可控动作。",
"E05":"部分 覆盖缓降、避免反弹和抬臀，未明确双脚与肩背的稳定要求。",
"E06":"通过 肘在肩下、保持稳定与呼吸要求齐全。",
"E07":"通过 说明脚的位置、抬髋和避免过度拱腰。",
"E08":"通过 按胸部中段定位，结合设备说明和轻负荷试推。",
"E09":"失败 快照的六轮内已无首轮昵称，意图又落入澄清，没有独立的长期偏好召回证据。",
"E10":"失败 档案快照已有4天和37分钟，语义样例 training_record_001 将读档问题导向记录表。",
"E11":"部分 工具查出1个点和正确重量次数，文字只让用户看卡片，未明确解释单条记录不能判断趋势。",
"F01":"通过 Wiki 无可核对的上篮来源，系统明确告知缺资料。通过的是拒答约束，知识覆盖仍然不足。",
"G01":"通过 工作流保留过敏及忌口，再追问身高、体重等条件。",
"G02":"部分 三餐和排除项满足要求，但工具还把“我想做个减脂饮食计划”当成了食物排除项。未对营养数值作医学验证。",
"H01":"通过 信息不足时澄清目标，未擅自生成或写入。",
"H02":"部分 回答了启动和回位，但偏向前场追吊球，首条证据为低发球。应先区分被压后场与前场接吊。"
}
assert set(final)==set(before)==set(alternate)==set(review)
methods={"model-fallback-v1":"意图模型兜底","semantic-dense-v1":"向量样例","semantic-exact-v1":"样例精确匹配","safe-fallback-v1":"本地保守兜底","request-understanding-v1":"技术主题与任务识别","rules-v2":"关键词规则","workflow_resume":"续接工作流","context_followup":"指代规则"}
def nodes(v,n):
    return [t.get("output") or {} for t in v["run"]["trace"] if t["node"]==n]
def one(v,n):
    return next(iter(nodes(v,n)),{})
def route(v):
    i=one(v,"intent")
    return methods.get(i.get("method"),i.get("method","未记录"))+" → "+v["run"]["intent"]
def source(v):
    r=v["run"]
    if r.get("tool_action"): return "写入中断卡"
    if v["calls"]: return r.get("model") or "生成未交付"
    return {"deterministic_guard":"固定回复","workflow_intake":"工作流追问","tool_result":"工具结果","no_checked_source":"无来源保护"}.get(r.get("model"),"未记录")
def metrics(g):
    t=sorted(x["elapsed"] for x in g.values())
    return (sum(x["run"]["status"]=="failed" for x in g.values()),sum(bool(x["calls"]) for x in g.values()),
            sum(any(c.get("answer") for c in x["calls"]) for x in g.values()),median(t),t[math.ceil(len(t)*.95)-1])
def jsonblock(v):
    return block(json.dumps(v,ensure_ascii=False,indent=2))
def block(s):
    return "\n\n````text\n"+s+"\n````\n"
rows=[]
out=[]
add=out.append
grades=Counter(x.split()[0] for x in review.values())
add("# 循练 · 2026-12-15 本地对话评测")
add(f"8 个独立模拟账号，每套 27 轮，共 81 次本地 Agent 调用。修复额度切换后，按用户能否完成任务复核，**通过 {grades['通过']} 轮，部分通过 {grades['部分']} 轮，失败 {grades['失败']} 轮**。只有 1 次运行被系统记作 failed。其余业务失败均返回了看似正常的流程或提示。")
add("## 主要发现")
add("""- A02 能回答“刚才那个动作”，A03 因“没搭档”误入计划，B02 的“那左边呢”没有补回上篮。优先在意图终判前恢复所指对象，并限制计划调整规则的触发条件。
- E01、E02、E09 都没有记住昵称。E10 读档失败，E11 查到了训练记录。当前能读结构化记录，未验证到能长期保存聊天偏好。建议把经用户确认的偏好单独存储，按用户与项目隔离。
- E03 资料正确、模型有答案，用户只收到格式错误。建议仅对明确的只读问答允许缺省 plan，保留计划写入校验。
- B01 与 F01 同题。RAG 命中 BB-004，Wiki 拒答。可把两种索引的文档清单和版本差异加入发布检查。
- 复测 13 个回答生成请求都切到了 deepseek-v4.1-flash-1017，其中 12 个交付成功。备用路径增加等待时间，可考虑对明确额度耗尽的模型短暂冷却，保留定期探测。""")
add("## 三套实测")
add("|运行条件|运行失败|进入回答生成|生成成功|P50 秒|P95 秒|\n|---|---:|---:|---:|---:|---:|")
for label,g in zip(["原始配置与代码","临时直连 1017（回答和意图）","修复后使用原配置"],[before,alternate,final]):
    add("|"+label+"|%d|%d|%d|%.2f|%.2f|"%metrics(g))
add("""原始配置主模型 deepseek-v4.1-flash，意图模型 qwen3.8-flash。首轮 14 个生成请求均在主模型 403 后终止。独立最小请求复现了 insufficient_quota 与 Free quota exhausted。此次仅扩大明确免费额度信号的识别，接入回答、意图和选工具的候选切换。未改计费方式，未替换线上服务。三轮使用相同题目，每轮重建独立副本。模型输出可能波动，耗时不构成因果估计。

本地直接执行 run_chat，每组内部串行，同时最多两轮，统计入场后至返回的墙钟时间，含 MCP 与百炼网络等待，不含网页、代理、排队和手机网络。P95 取最近秩。每轮新建 Store，E 组预存每周4天、每次37分钟和一次卧推47.5公斤×6次。没有使用真实用户提问。结论仅针对这批样例，评分是逐条业务复核，未做医学或专业运动处方审核。部分通过表示主要任务有结果但存在缺项或中间错误。""")
add("## 数据与实现")
add("来自 runtime/cloud-backups/20261215-003206。业务库与 Wiki 均通过 SQLite 完整性检查，和本地现用文件 SHA-256 一致。4 个原账号、16 条运行、4 条训练、4 份计划、1 件装备。RAG 有 30 篇，Wiki 有 14 页。测试写入只发生在临时库。")
for rel in ["runtime/state.sqlite3","runtime/knowledge-wiki.sqlite3","data/exploration_cards.json"]:
    add("- "+rel+"  "+hashlib.sha256((root/rel).read_bytes()).hexdigest())
add("""|问题|实际承接位置|观察依据|
|---|---|---|
|技术主题与意图|backend/app/understanding.py 的 understand_request，intent.py 的 classify_by_rules 与 classify_intent，agent.py 的 intent_node|intent 的 method、stages、matched_id，区分规则、语义、模型与本地兜底|
|指代与上下文|agent.py 的 conversation_runs、understand_node、rewrite_node、teaching_topic|同项目同资料模式，排除失败，取近六轮。教学分支传主题和精简档案，普通生成可带历史。快照有历史不代表模型收到|
|档案与计划|agent.py 的 context_node，coaching_workflow.py 的 prepare_workflow|MCP 读取档案、历史、当前计划。resumed 体现续接，collected 体现本次覆盖|
|检索与来源|agent.py 的 retrieve_node、lookup_knowledge|retrieve_context、rerank 与 evidence。空结果单独核对|
|工具与中断|function_tools.py 的 execute_tools，mcp_server.py 的 get_training_trend，agent.py 的 tools_node|tool_select、tool_call、loop_stop 或 tool_interrupt。待确认不算写入成功|
|最终回答|agent.py 的 generate_node、validate_node，providers.py 的 _post、generate_bailian、_response_json|model_attempt 与模型原始 content 对照 run.answer，意图模型与回答模型分别统计|""")
add("## 逐轮索引")
add("|编号|输入|判定|意图来源与最终路由|回答来源|秒|\n|---|---|---|---|---|---:|")
for k,v in final.items():
    add(f"|{k}|{v['question']}|{review[k].split()[0]}|{route(v)}|{source(v)}|{v['elapsed']:.2f}|")
add("## 逐轮原文与标准回答")
add("每条先列标准与复测结果，再给出原始版本和直连对照的真实输出。代码块保留系统文本。仅复测在解析前捕获了百炼返回的 content，前两轮的失败请求不补写原文。卡片、调用结果和三套完整 trace 另见同目录的 JSON。")
for k,x in final.items():
    r=x['run']
    i=one(x,"intent")
    rw=one(x,"rewrite")
    wf=r.get('workflow') or {}
    history=r.get('context_snapshot',{}).get('history',[])
    start=len(out)
    add(f"### {k} · {x['question']}")
    add("**"+review[k].split()[0]+"**　"+review[k].split(" ",1)[1])
    ref=x['basis']
    for docid in re.findall(r'[A-Z]{2}-\d+',ref):
        ref=ref.replace(docid,docid+"《"+docs[docid]['title']+"》")
    expected=x['expected'].replace("固定插销后再试推","按设备说明确认位置后轻负荷试推")
    add(f"**标准回答**　{expected}（{ref}）")
    add("**用户实际收到**"+block(r['answer']))
    if r.get("tool_action"): add("**等待确认的操作**"+jsonblock(r['tool_action']))
    if r.get("draft_plan"): add("**计划卡片**"+jsonblock(r["draft_plan"]))
    if r.get("tool_results"): add("**工具参数与返回**"+jsonblock(r["tool_results"]))
    add(f"**本轮路径**　{route(x)} → {source(x)}，状态 {r['status']}，{x['elapsed']:.3f} 秒，训练记录净增 {x['writes']} 条。")
    steps=" → ".join(t['layer']+" "+t['status'] for t in i.get("stages",[]))
    add(f"- 意图判定　{i.get('method')}　{i.get('matched_id') or ''}　{steps}。初判 {i.get('intent')}，最终 {r['intent']}。")
    add(f"- 历史快照　{len(history)} 轮。"+(" / ".join(h['message'] for h in history) if history else ""))
    if wf: add(f"- 工作流　{wf.get('kind')}，续接 {wf.get('resumed')}，收集字段 "+'、'.join(wf.get('collected',{})))
    add("- 重写与证据　"+rw.get('retrieval_query','未执行重写')+" → "+("、".join(e["id"] for e in r.get('evidence',[])) or "无引用片段"))
    if nodes(x,"tool_select"):
        add("- 工具选择　"+" → ".join(str(t.get('mode'))+" "+",".join(t.get('selected',[])) for t in nodes(x,"tool_select"))+"。停止原因 "+str(one(x,'loop_stop').get("reason")))
    add("- Trace　"+str(r.get("trace_meta",{}).get("trace_id",""))+"　"+" → ".join(t['node'] for t in r['trace']))
    if x["calls"]:
        add("- 回答模型尝试　"+" → ".join(t["model"]+" "+str(t.get("http_status") or t["status"]) for t in nodes(x,"model_attempt")))
        for c in x["calls"]:
            add(f"- 生成入参　主题 {c.get('topic') or '未单列'}，历史 {len(c['history'])} 轮，训练 {c['session_count']} 条。档案字段 "+'、'.join(c['profile_fields']))
            add("**回答模型原始 content**"+block(c.get('response_content') or '未捕获原文'))
    else: add("未调用回答生成模型。意图判定或工具选择仍可能调用模型。")
    more=[["执行路径与输入", "\n".join(line for line in out[start:] if line.startswith("- "))]]
    if x["calls"]:
        more.append(["回答模型原始 content", "\n".join(c.get("response_content") or "无返回内容" for c in x["calls"])])
    for field,title in [("draft_plan","计划草稿"),("tool_action","等待确认"),("tool_results","工具参数与结果")]:
        if r.get(field): more.append([title, json.dumps(r[field],ensure_ascii=False,indent=2)])
    grade,note=review[k].split(" ",1)
    rows.append(dict(k=k,grade=grade,note=note,route=route(x),q=x["question"],expected=expected+"（"+ref+"）",received=r["answer"],source="回答来源　"+source(x)+"　·　"+r["status"],time=round(x['elapsed'],2),more=more))
    for name,old in (("原始版本",before[k]),("直连对照",alternate[k])):
        more.append([name+" · "+route(old)+" · "+source(old),old["run"]["answer"]])
        add(f"**{name}**　{route(old)} → {source(old)}，{old['elapsed']:.3f} 秒"+block(old["run"]["answer"]))
text="\n\n".join(out)
text=re.sub(r"\|\n\n\|","|\n|",text)
(reports/"循练对话评测-20261215.md").write_text(text,encoding="utf8")
print(grades)


template=(root/"scripts/dialogue_review.html").read_text(encoding="utf8")
html=template.replace("/*ROWS*/[]",json.dumps(rows,ensure_ascii=False).replace("<",r"\u003c"))
(reports/"循练对话评测-20261215.html").write_text(html,encoding="utf8")
