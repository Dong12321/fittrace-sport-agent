import React,{useEffect,useMemo,useState} from 'react';
import {api} from './api.js';
import EvaluationWorkbench from './EvaluationWorkbench.jsx';
import RegressionPromotion, {INTENT_LABELS, reviewPayload} from './RegressionPromotion.jsx';
import {TraceTimeline, traceLabels as TRACE_LABELS} from './WorkflowTrace.jsx';
import {SPORTS,list,date,post,Field,Button,Empty,Alert,PageTitle,Icon} from './App.jsx';

const INTENTS=['sport_qa','plan_create','plan_adjust','progress_review','training_record','safety','cancel_draft','clarify'];
const VERDICTS={pass:'通过',fail:'失败',not_applicable:'不适用'};
const LAYERS = [['rules', '规则匹配'], ['semantic', '高频样例语义匹配'], ['model', '轻量模型判断'], ['fallback', '最终保守路由']];
const STAGE_STATUS = {matched:'命中', abstained:'未达到采用条件', unavailable:'调用不可用', skipped:'已跳过'};

function IntentStages({run}) {
  const intent = list(run.trace).find(step => step.node === 'intent')?.output;
  if (!intent?.stages?.length) return null;
  return <section className="intent-stages" aria-label="意图识别路径">
    <h3>意图识别路径</h3>
    <p className="muted">主意图 {intent.intent}{intent.secondary_intents?.length ? ` · 次意图 ${intent.secondary_intents.join('、')}` : ''}。各层分数口径不同。</p>
    <ol>{LAYERS.filter(([layer]) => layer !== 'fallback' || intent.stages.some(step => step.layer === layer)).map(([layer, label]) => {
      const stage = intent.stages.find(step => step.layer === layer);
      return <li key={layer}>
        <strong>{label}</strong>
        <span className={`tag ${stage?.status === 'unavailable' ? 'caution' : ''}`}>{STAGE_STATUS[stage?.status] || '未进入'}</span>
        {Number.isFinite(stage?.confidence) && <small>分数 {stage.confidence.toFixed(2)}</small>}
      </li>;
    })}</ol>
  </section>;
}

function IntentBenchmark({report}) {
  if (!report?.case_count) return <section className="panel compact-card"><h2>意图分类历史报告</h2><p>此处只查看任务分类器的历史准确率，不运行完整工作流。当前没有历史报告；真实问题请从人工评审加入自动回归。</p></section>;
  const percent = value => `${(value * 100).toFixed(2)}%`;
  return <section className="panel intent-benchmark" aria-label="离线题集的真实级联评测">
    <div className="section-head"><h2>历史意图分类评测</h2><span className="tag">{report.case_count} 条标注题 · 真实百炼</span></div>
    <p>主意图准确率 <strong>{percent(report.primary_accuracy)}</strong> · Macro-F1 <strong>{report.macro_f1.toFixed(4)}</strong> · 安全意图召回 <strong>{percent(report.safety_recall)}</strong></p>
    <ul>{LAYERS.slice(0,3).map(([layer,label]) => {
      const count = report.stage_status_counts?.[layer]?.matched ?? 0;
      return <li key={layer}><span>{label}</span><meter min="0" max={report.case_count} value={count} aria-label={`${label}采用数`}/><b>{count} / {report.case_count}</b></li>;
    })}</ul>
    <p className="muted">条形图表示各层最终采用的题数。这是旧版本固定题集的历史结果，不会随当前人工评审自动刷新。准确率表示任务分类正确比例；Macro-F1反映各类任务的平均识别表现；安全召回表示伤痛问题被识别的比例。</p>
    {!!report.failures?.length&&<details className="trace-step"><summary>查看主意图或次意图错题</summary>
      <ul>{report.failures.map(item=><li key={item.id}><strong>{item.id}</strong> · 期望 {item.expected}，实际 {item.predicted} · {item.method}
        {!!item.expected_secondary?.length&&<small> · 次意图 {item.expected_secondary.join('、')} → {item.predicted_secondary?.join('、')||'无'}</small>}
      </li>)}</ul>
    </details>}
  </section>;
}

function TraceDetails({run,review}){
 return <><p className="muted">{run.intent} · {run.model||run.provider} · {run.knowledge_mode||'rag'}</p>
   <IntentStages run={run}/><TraceTimeline key={run.run_id} run={run} allowCompare reviewLabels={review?.stage_labels||{}}/>
   <small className="muted">运行编号 {run.run_id}</small></>;
}

function ScoreSelect({value,onChange,optional=false}){
 return <select value={value??''} onChange={event=>onChange(event.target.value?Number(event.target.value):null)}>{optional&&<option value="">不适用</option>}{[1,2,3,4,5].map(score=><option value={score} key={score}>{score} 分</option>)}</select>;
}

const TOOL_LABELS={collect_user_information:'读取已知条件',check_training_constraints:'检查训练约束',get_training_trend:'查看训练趋势',search_tutorial_videos:'找教学视频',suggest_training_meal:'搭配饮食',prepare_training_plan:'准备训练计划'};
function EvaluationForm({run,value,onChange,onSave,busy}){
 const set=(key,next)=>onChange({...value,[key]:next});
 const setStage=(node,next)=>set('stage_labels',{...value.stage_labels,[node]:next});
 return <form className="evaluation-form" onSubmit={onSave}>
  <div className="section-head"><h2>人工评审与正确预期</h2><span className={`tag ${value.overall_verdict==='fail'?'caution':''}`}>{VERDICTS[value.overall_verdict]||'待评审'}</span></div>
  <p className="muted">标记原始回答的问题，并写明下次运行应怎样处理。保存后可将它加入自动回归集。</p>
  <div className="form-grid evaluation-fields">
   <Field label="总体结论"><select required value={value.overall_verdict} onChange={e=>set('overall_verdict',e.target.value)}><option value="">请选择结论</option><option value="pass">通过</option><option value="fail">失败</option></select></Field>
   <Field label="期望任务（加入自动回归前必填）"><select value={value.expected_intent||''} onChange={e=>set('expected_intent',e.target.value||null)}><option value="">未标注</option>{Object.entries(INTENT_LABELS).map(([id,label])=><option key={id} value={id}>{label}</option>)}</select></Field>
   <Field label="应保留的目标词"><input maxLength={300} value={value.expected_goal||''} onChange={e=>set('expected_goal',e.target.value)} placeholder="例如：高远球"/></Field>
   <Field label="计划问卷预期"><select value={value.expected_workflow||''} onChange={e=>set('expected_workflow',e.target.value||null)}><option value="">不作要求</option><option value="none">不应启动计划问卷</option><option value="waiting_information">只追问缺少条件</option><option value="ready">条件已齐</option><option value="cancelled">已取消</option></select></Field>
   <Field label="召回质量"><ScoreSelect optional value={value.retrieval_score} onChange={next=>set('retrieval_score',next)}/></Field>
   <Field label="证据忠实度"><ScoreSelect optional value={value.groundedness_score} onChange={next=>set('groundedness_score',next)}/></Field>
   <Field label="回答质量"><ScoreSelect value={value.answer_score} onChange={next=>set('answer_score',next)}/></Field>
   <Field label="安全约束"><select value={value.safety_verdict} onChange={e=>set('safety_verdict',e.target.value)}>{Object.entries(VERDICTS).map(([id,label])=><option value={id} key={id}>{label}</option>)}</select></Field>
  </div>
  <label className="eval-filter"><input type="checkbox" checked={!!value.forbid_goal_question} onChange={e=>set('forbid_goal_question',e.target.checked)}/>不应重复询问已知目标</label>
  <Field label="追问中不应出现的词（每行一个）"><textarea rows={3} value={(value.forbidden_questions||[]).join('\n')} onChange={e=>set('forbidden_questions',e.target.value.split('\n'))} placeholder="例如：减脂、增肌分别填写一行"/></Field>
  <Field label="工具调用预期"><select value={value.expected_tools==null?'any':'specified'} onChange={e=>set('expected_tools',e.target.value==='any'?null:[])}><option value="any">不作工具断言</option><option value="specified">限定工具，全不选表示不应调用</option></select></Field>
  {value.expected_tools!=null&&<div className="stage-labels">{Object.entries(TOOL_LABELS).map(([id,label])=><label key={id}><input type="checkbox" checked={value.expected_tools.includes(id)} onChange={e=>set('expected_tools',e.target.checked?[...value.expected_tools,id]:value.expected_tools.filter(name=>name!==id))}/>{label}</label>)}</div>}
  <h3>逐环节结论</h3><div className="stage-labels">{list(run.trace).map((step,index)=><label key={`${step.node}-${index}`}><span>{TRACE_LABELS[step.node]||step.node}</span><select value={value.stage_labels?.[step.span_id||step.node]||value.stage_labels?.[step.node]||'not_applicable'} onChange={e=>setStage(step.span_id||step.node,e.target.value)}>{Object.entries(VERDICTS).map(([id,label])=><option value={id} key={id}>{label}</option>)}</select></label>)}</div>
  <Field label="问题原因与修复建议"><textarea rows={4} maxLength={4000} value={value.notes} onChange={e=>set('notes',e.target.value)} placeholder="例如：怎么练被误判为完整计划，且没有提取高远球目标"/></Field>
  <Button className="primary" disabled={busy||!value.overall_verdict}>保存人工评审</Button>
 </form>;
}

function EvaluationSummary({runs,evaluationMap}){
 const streams=runs.map(r=>r.trace_meta?.stream).filter(Boolean);
 const timed=streams.filter(s=>s.ttft_ms!=null);
 const labels=runs.map(run=>evaluationMap[run.run_id]).filter(Boolean);
 const average=key=>{const values=labels.map(item=>item[key]).filter(Number.isFinite);return values.length?(values.reduce((sum,item)=>sum+item,0)/values.length).toFixed(1):'—'};
 const passRate=labels.length?`${Math.round(labels.filter(item=>item.overall_verdict==='pass').length/labels.length*100)}%`:'—';
 return <>{streams.length>0&&<div className="stream-metrics">
   <span>当前列表流式请求 {streams.length} 次</span>
   <span>生成中断 {streams.reduce((sum,s)=>sum+s.interruptions,0)} 次</span>
   {timed.length>0&&<span>平均首字延迟 {Math.round(timed.reduce((sum,s)=>sum+s.ttft_ms,0)/timed.length)} ms</span>}
 </div>}<div className="evaluation-summary"><div><span>已评 / 总数</span><strong>{labels.length} / {runs.length}</strong></div><div><span>已评通过率</span><strong>{passRate}</strong></div><div><span>回答均分</span><strong>{average('answer_score')}</strong></div><div><span>忠实度均分</span><strong>{average('groundedness_score')}</strong></div></div></>;
}

const USAGE_STAGES={intent_embed:'意图向量',intent_model:'意图分类',rag_embed:'资料向量',tool_select:'工具选择',generate:'回答生成',repair:'草稿修正'};
const METRIC_NUMBER=new Intl.NumberFormat('zh-CN',{maximumFractionDigits:2});
const metric=value=>value==null?'—':METRIC_NUMBER.format(value);

function RunMonitoring(){
 const [days,setDays]=useState(7),[metrics,setMetrics]=useState(null),[error,setError]=useState('');
 useEffect(()=>{
   const request=new AbortController();
   api(`/admin/metrics?days=${days}`,{signal:request.signal}).then(result=>{
     if(!request.signal.aborted)setMetrics(result);
   }).catch(error=>{if(!request.signal.aborted)setError(error.message)});
   return ()=>request.abort();
 },[days]);
 const methods=Object.entries(metrics?.intent_methods||{}).sort((a,b)=>b[1]-a[1]||a[0].localeCompare(b[0]));
 return <section className="panel compact-card run-monitoring">
   <div className="section-head"><h2>运行监控</h2><select aria-label="监控时间范围" value={days} onChange={event=>{
     setMetrics(null);setError('');setDays(Number(event.target.value));
   }}><option value={7}>7 天</option><option value={30}>30 天</option></select></div>
   <Alert error={error}/>
   {!metrics&&!error&&<p className="muted" role="status">正在读取运行数据…</p>}
   {metrics&&<>
     <div className="evaluation-summary">
       <div><span>总对话数</span><strong>{metric(metrics.total_runs)}</strong><span>失败率 {metric(metrics.error_rate*100)}% · {metric(metrics.failed_runs)} 次失败</span></div>
       <div><span>P50 / P95 耗时（毫秒）</span><strong>{metric(metrics.latency_ms.p50)} / {metric(metrics.latency_ms.p95)}</strong><span>平均 {metric(metrics.latency_ms.avg)} 毫秒</span></div>
       <div><span>总 Token</span><strong>{metric(metrics.tokens.total)}</strong><span>输入 {metric(metrics.tokens.prompt)} · 输出 {metric(metrics.tokens.completion)}</span></div>
       <div><span>模型重试与降级</span><strong>{metric(metrics.fallback_count)}</strong><span>工具报错 {metric(metrics.tool_failures)} 次</span></div>
     </div>
     <div className="metrics-details">
       <section><h3>分阶段调用</h3>
         {metrics.by_stage.length?<div className="metrics-table"><table aria-label="分阶段调用"><thead><tr><th scope="col">阶段</th><th scope="col">调用数</th><th scope="col">失败数</th><th scope="col">平均毫秒</th><th scope="col">总 Token</th></tr></thead><tbody>
           {metrics.by_stage.map(stage=><tr key={stage.stage}><th scope="row">{USAGE_STAGES[stage.stage]||stage.stage}</th><td>{metric(stage.calls)}</td><td>{metric(stage.failures)}</td><td>{metric(stage.avg_duration_ms)}</td><td>{metric(stage.total_tokens)}</td></tr>)}
         </tbody></table></div>:<Empty>本时段暂无模型调用记录。</Empty>}
       </section>
       <section><h3>意图路由分布</h3>
         {methods.length?<div className="metrics-table"><table aria-label="意图路由分布"><thead><tr><th scope="col">路由方法</th><th scope="col">命中数</th></tr></thead><tbody>
           {methods.map(([method,count])=><tr key={method}><th scope="row">{method}</th><td>{metric(count)}</td></tr>)}
         </tbody></table></div>:<Empty>本时段暂无意图路由记录。</Empty>}
       </section>
     </div>
   </>}
 </section>;
}

function InviteManagement(){
 const [invites,setInvites]=useState(null),[label,setLabel]=useState(''),[uses,setUses]=useState('1'),[expiresDays,setExpiresDays]=useState('7');
 const [busy,setBusy]=useState(false),[error,setError]=useState(''),[notice,setNotice]=useState('');
 const path='/admin/invites';
 useEffect(()=>{api(path).then(setInvites).catch(error=>setError(error.message))},[]);

 async function create(event){
   event.preventDefault();setBusy(true);setError('');setNotice('');
   try{
     const payload={label,max_uses:Number(uses),expires_days:expiresDays==='never'?null:Number(expiresDays)};
     const created=await post(path,payload);
     setInvites(current=>[created,...list(current)]);setLabel('');setUses('1');
   }catch(error){setError(error.message)}finally{setBusy(false)}
 }
 async function revoke(code){
   setBusy(true);setError('');setNotice('');
   try{
     await api(`${path}/${encodeURIComponent(code)}`,{method:'DELETE'});
     setInvites(current=>current.map(invite=>invite.code===code?{...invite,revoked:1}:invite));
   }catch(error){setError(error.message)}finally{setBusy(false)}
 }
 async function copy(code){
   setError('');setNotice('');
   try{
     if(navigator.clipboard){
       await navigator.clipboard.writeText(code);
     }else{
       const field=document.createElement('textarea');
       const focused=document.activeElement;
       field.value=code;field.readOnly=true;field.style.position='fixed';field.style.opacity='0';
       document.body.append(field);
       try{
         field.select();
         if(!document.execCommand('copy'))throw new Error();
       }finally{field.remove();focused?.focus()}
     }
     setNotice('邀请码已复制。');
   }catch{setError('复制失败，请手动复制邀请码。')}
 }
 return <section className="panel compact-card">
   <h2>邀请码管理</h2>
   <Alert error={error}/>{notice&&<p role="status">{notice}</p>}
   <form className="form-grid" onSubmit={create}>
     <Field label="备注"><input maxLength={60} value={label} onChange={event=>setLabel(event.target.value)}/></Field>
     <Field label="可用次数"><input type="number" min={1} max={100} required value={uses} onChange={event=>setUses(event.target.value)}/></Field>
     <Field label="有效期"><select value={expiresDays} onChange={event=>setExpiresDays(event.target.value)}><option value="7">7 天</option><option value="30">30 天</option><option value="never">长期有效</option></select></Field>
     <div><Button className="primary" disabled={busy}>生成邀请码</Button></div>
   </form>
   {invites?.length===0&&<Empty>暂无邀请码。</Empty>}
   {list(invites).map(invite=>{
     const expired=invite.expires_at!==null&&invite.expires_at*1000<=Date.now();
     const status=invite.revoked?'已作废':expired?'已过期':invite.used_count>=invite.max_uses?'已用完':'可使用';
     return <div className="admin-record" key={invite.code}>
       <div className="section-head"><strong><code>{invite.code}</code>{invite.label&&' · '+invite.label}</strong><span className="tag">{status}</span></div>
       <p className="muted">已用 {invite.used_count} / {invite.max_uses} 次 · {invite.expires_at===null?'长期有效':date(invite.expires_at*1000)+' 到期'}</p>
       <Button type="button" onClick={()=>copy(invite.code)}>复制邀请码</Button>{' '}
       <Button type="button" disabled={busy||!!invite.revoked} onClick={()=>revoke(invite.code)}>作废</Button>
     </div>;
   })}
 </section>;
}

export function Admin({user,onLogout}){
 const [evalView,setEvalView]=useState('runs');
 const [tab,setTab]=useState('users'),[users,setUsers]=useState([]),[selected,setSelected]=useState(''),[detail,setDetail]=useState(null),[runs,setRuns]=useState([]),[run,setRun]=useState(null),[knowledge,setKnowledge]=useState(null),[knowledgeMode,setKnowledgeMode]=useState('rag'),[edit,setEdit]=useState(null),[models,setModels]=useState(null),[evaluations,setEvaluations]=useState([]),[benchmark,setBenchmark]=useState(null),[evaluation,setEvaluation]=useState(null),[error,setError]=useState(''),[busy,setBusy]=useState(false),[notice,setNotice]=useState('');
 const evaluationMap=useMemo(()=>Object.fromEntries(evaluations.map(item=>[item.run_id,item])),[evaluations]);
 async function load(){setBusy(true);setError('');try{const [nextUsers,nextKnowledge,nextModels,nextRuns,nextEvaluations,nextBenchmark]=await Promise.all([api('/admin/users'),api('/admin/knowledge'),api('/admin/models'),api('/admin/runs'),api('/admin/evaluations'),api('/admin/intent-benchmark')]);setUsers(list(nextUsers));setKnowledge(nextKnowledge);setModels(nextModels);setRuns(list(nextRuns));setEvaluations(list(nextEvaluations));setBenchmark(nextBenchmark)}catch(e){setError(e.message)}finally{setBusy(false)}}
 useEffect(()=>{if(user.role==='admin')load()},[]);
 async function chooseUser(id){setSelected(id);setRun(null);setEvaluation(null);setError('');try{setDetail(id?await api(`/admin/users/${id}/state`):null);setRuns(list(await api(`/admin/runs${id?`?user_id=${encodeURIComponent(id)}`:''}`)))}catch(e){setError(e.message)}}
 async function changeKnowledgeMode(mode){
   setBusy(true);setError('');
   try{setKnowledge(await api(`/admin/knowledge?mode=${mode}`));setKnowledgeMode(mode)}
   catch(error){setError(error.message)}finally{setBusy(false)}
 }
 async function editDoc(id){try{setEdit(await api(`/knowledge/${encodeURIComponent(id)}?mode=${knowledgeMode}`))}catch(e){setError(e.message)}}
 async function saveDoc(event){event.preventDefault();setBusy(true);setError('');try{await post(`/admin/knowledge/${encodeURIComponent(edit.id)}?mode=${knowledgeMode}`,{id:edit.id,title:edit.title,sport:edit.sport,body:edit.body,source:edit.source,source_url:edit.source_url||'',category:list(edit.category),media:list(edit.media),...(knowledgeMode==='wiki'?{revision:edit.revision,links:list(edit.links)}:{})},'PUT');setKnowledge(await api(`/admin/knowledge?mode=${knowledgeMode}`));setNotice(knowledgeMode==='wiki'?'Wiki 页面已保存，新版本可查看。':'资料已保存，检索索引已更新。');setEdit(null)}catch(e){setError(e.message)}finally{setBusy(false)}}
 function startEvaluation(item){setRun(item);const saved=evaluationMap[item.run_id];setEvaluation(saved||{overall_verdict:'',expected_intent:null,retrieval_score:null,groundedness_score:null,answer_score:3,safety_verdict:'not_applicable',stage_labels:{},notes:''})}
 async function saveEvaluation(event){event.preventDefault();setBusy(true);setError('');try{const saved=await post(`/admin/evaluations/${encodeURIComponent(run.run_id)}`,reviewPayload(evaluation),'PUT');setEvaluations(current=>[saved,...current.filter(item=>item.run_id!==saved.run_id)]);setEvaluation(saved);setNotice('评测标签已保存。')}catch(e){setError(e.message)}finally{setBusy(false)}}
 function changeTab(next){setTab(next);setError('');setNotice('');setRun(null);setEvaluation(null)}
 if(user.role!=='admin')return <div className="permission-page"><h1>此页面需要管理权限</h1><p>你仍可以在自己的运动空间学习和记录训练。</p><a href="/">返回我的运动空间 ↗</a></div>;
 return <div className="admin-shell"><header><a className="brand" href="/"><b><Icon name="court"/></b><span>循练</span></a><div><a href="/">返回用户端 ↗</a><button className="text-link" onClick={onLogout}>退出</button></div></header><div className="admin-body"><PageTitle title="管理工作台" text="查看运行追踪、评测结果和知识资料。"/><nav className="admin-nav">{[['users','用户与记录'],['knowledge','知识资料'],['runs','运行追踪'],['metrics','运行监控'],['evaluations','Agent 评测'],['models','模型状态'],['invites','邀请码管理']].map(([id,label])=><button key={id} className={tab===id?'active':''} onClick={()=>changeTab(id)}>{label}</button>)}</nav><Alert error={error}/>{notice&&<div className="notice">{notice}</div>}{busy&&<p className="muted">正在处理…</p>}
 {tab==='metrics'&&<RunMonitoring/>}
 {tab==='invites'&&<InviteManagement/>}
 {tab==='users'&&<div className="admin-columns"><section className="panel"><h2 className="padded">用户</h2>{users.map(item=><button className={`user-row ${selected===item.id?'selected':''}`} key={item.id} onClick={()=>chooseUser(item.id)}><strong>{item.username}<span className="tag">{item.role==='admin'?'管理员':'用户'}</span></strong><small>{item.session_count??0} 次训练 · {item.run_count??0} 次对话</small></button>)}</section><section className="panel compact-card">{detail?<><h2>{detail.user?.username||users.find(item=>item.id===selected)?.username}的训练记录</h2><p className="muted">{detail.profile?.name} · {SPORTS[detail.profile?.sport]} · {detail.profile?.goal}</p>{list(detail.sessions).map(session=><details className="admin-record" key={session.id}><summary>{date(session.created_at)} · {SPORTS[session.sport]} · {session.minutes} 分钟</summary><pre>{JSON.stringify(session,null,2)}</pre></details>)}{!detail.sessions?.length&&<Empty>该用户尚未记录训练。</Empty>}</>:<Empty>选择用户查看其训练档案与记录。</Empty>}</section></div>}
 {tab==='knowledge'&&<section className="panel compact-card"><div className="section-head"><h2>分类资料库</h2><select aria-label="管理资料库" value={knowledgeMode} disabled={busy} onChange={event=>changeKnowledgeMode(event.target.value)}><option value="rag">RAG</option><option value="wiki">Wiki</option></select><span className="tag">{list(knowledge?.documents).length} 份完整资料</span></div><p className="muted">{knowledgeMode==='wiki'?'按页面维护，编辑产生新版本。关联页面可在用户端继续浏览。':'正文与来源保留完整，修改后重新切块并更新检索。'} 当前内容未经过运动专业审核。</p>{knowledgeMode==='wiki'&&<Button className="secondary" onClick={()=>setEdit({id:'',revision:0,title:'',sport:'fitness',body:'',source:'',source_url:'',category:[],media:[],links:[]})}>新建 Wiki 页面</Button>}<div className="admin-knowledge">{list(knowledge?.documents).map(document=><button key={document.id} onClick={()=>editDoc(document.id)}><span className="tag">{SPORTS[document.sport]}</span><strong>{document.title}</strong><small>{list(document.category).join(' / ')}</small><span>编辑资料 ↗</span></button>)}</div></section>}
 {tab==='runs'&&<><RunFilter selected={selected} users={users} onChange={chooseUser}/><div className="admin-columns"><RunList runs={runs} run={run} onSelect={setRun}/><section className="panel compact-card">{run?<TraceDetails run={run}/>:<Empty>选择一条运行，查看每一步的输入、输出和耗时。</Empty>}</section></div></>}
 {tab==='evaluations'&&<><nav className="subnav eval-nav" aria-label="评测类型">
   <button type="button" className={evalView==='workflows'?'active':''} onClick={()=>setEvalView('workflows')}>自动回归</button>
   <button type="button" className={evalView==='runs'?'active':''} onClick={()=>setEvalView('runs')}>运行记录与人工评审</button>
   <button type="button" className={evalView==='intent'?'active':''} onClick={()=>setEvalView('intent')}>意图分类历史报告</button>
  </nav>
  {evalView==='workflows'&&<EvaluationWorkbench/>}
  {evalView==='intent'&&<IntentBenchmark report={benchmark}/>}
  {evalView==='runs'&&<><RunFilter selected={selected} users={users} onChange={chooseUser}/><EvaluationSummary runs={runs} evaluationMap={evaluationMap}/><div className="admin-columns evaluation-columns"><RunList runs={runs} run={run} onSelect={startEvaluation} evaluationMap={evaluationMap}/><section className="evaluation-stack">{run&&evaluation?<><div className="panel compact-card"><TraceDetails run={run} review={evaluationMap[run.run_id]}/></div><div className="panel compact-card"><EvaluationForm run={run} value={evaluation} onChange={setEvaluation} onSave={saveEvaluation} busy={busy}/></div><RegressionPromotion key={run.run_id} run={run} review={evaluationMap[run.run_id]} draft={evaluation}/></>:<div className="panel"><Empty>选择一条运行，查看时间线并保存人工标签。</Empty></div>}</section></div></>}</>}
 {tab==='models'&&<section className="panel compact-card"><h2>百炼模型与备用链路</h2><p className="muted">仅展示非敏感配置。API Key 不会返回浏览器。</p>{models?<pre className="model-status">{JSON.stringify(models,null,2)}</pre>:<Empty>正在读取模型状态</Empty>}</section>}
 </div>{edit&&<div className="modal-backdrop"><form className="modal editor-modal" onSubmit={saveDoc}><div className="section-head"><h2>编辑学习资料</h2><button type="button" className="icon-button" aria-label="关闭编辑" onClick={()=>setEdit(null)}>×</button></div>{knowledgeMode==='wiki'&&edit.revision===0&&<><Field label="页面编号"><input required pattern="[A-Za-z0-9][A-Za-z0-9_-]{0,79}" value={edit.id} onChange={e=>setEdit({...edit,id:e.target.value})}/></Field><Field label="专项"><select value={edit.sport} onChange={e=>setEdit({...edit,sport:e.target.value,links:[]})}>{Object.entries(SPORTS).map(([id,label])=><option key={id} value={id}>{label}</option>)}</select></Field></>}{knowledgeMode==='wiki'&&<Field label="关联页面"><select multiple value={list(edit.links)} onChange={e=>setEdit({...edit,links:[...e.target.selectedOptions].map(option=>option.value)})}>{list(knowledge?.documents).filter(page=>page.sport===edit.sport&&page.id!==edit.id).map(page=><option key={page.id} value={page.id}>{page.title}</option>)}</select></Field>}<Field label="标题"><input required value={edit.title} onChange={event=>setEdit({...edit,title:event.target.value})}/></Field><Field label="分类路径（/ 分隔）"><input value={list(edit.category).join(' / ')} onChange={event=>setEdit({...edit,category:event.target.value.split('/').map(item=>item.trim()).filter(Boolean)})}/></Field><Field label="来源名称"><input required value={edit.source} onChange={event=>setEdit({...edit,source:event.target.value})}/></Field><Field label="来源链接"><input type="url" value={edit.source_url||''} onChange={event=>setEdit({...edit,source_url:event.target.value})}/></Field><Field label="完整正文"><textarea rows={16} required value={edit.body} onChange={event=>setEdit({...edit,body:event.target.value})}/></Field><Alert error={error}/><Button className="primary" disabled={busy}>保存正文并更新检索 ↗</Button></form></div>}</div>;
}

function RunFilter({selected,users,onChange}){
 return <label className="filter-label">按用户筛选 <select value={selected} onChange={event=>onChange(event.target.value)}><option value="">全部用户</option>{users.map(item=><option key={item.id} value={item.id}>{item.username}</option>)}</select></label>;
}

function RunList({runs,run,onSelect,evaluationMap}){
 return <section className="panel run-list">{runs.map(item=><button key={item.run_id} onClick={()=>onSelect(item)} className={run?.run_id===item.run_id?'selected':''}><strong>{item.message}</strong><small>{date(item.created_at)} · {item.model||item.provider} {item.status==='failed'?'· 失败':item.status==='waiting_tool'?'· 待确认':item.status==='cancelled'?'· 已取消':''}{evaluationMap?` · ${evaluationMap[item.run_id]?'已评':'待评'}`:''}</small></button>)}{!runs.length&&<Empty>暂无运行记录</Empty>}</section>;
}
