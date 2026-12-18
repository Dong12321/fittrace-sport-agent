import React, {useEffect,useState} from 'react';
import {api} from './api.js';
import {TraceTimeline, RewriteComparison} from './WorkflowTrace.jsx';

const groupLabels = {workflow:'流程', intent:'意图识别', rewrite:'问题重写', retrieve:'召回与重写效果',
  tool_select:'工具选择', tool_call:'工具执行', tool_interrupt:'写入约束', tool_cancel:'取消', tool_execute:'确认写入', validate:'计划校验'};

function ScoreBreakdown({report}) {
  const counts = {};
  for(const row of report.cases) for(const check of row.checks) {
    const count=counts[check.stage]??={total:0,pass:0};
    count.total++;
    if(check.passed)count.pass++;
  }
  return <ul className="eval-bars">{Object.entries(counts).map(([stage,count])=><li key={stage}>
    <span>{groupLabels[stage]||stage}</span>
    <meter aria-label={groupLabels[stage]||stage} max={count.total} value={count.pass}/>
    <strong>{count.pass} / {count.total}</strong>
  </li>)}</ul>;
}

function AnswerCell({value}) {
  if(value==null)return <span>—</span>;
  if(typeof value==='object')return <code>{JSON.stringify(value)}</code>;
  return String(value);
}

export default function EvaluationWorkbench() {
  const [catalog,setCatalog]=useState(null),[history,setHistory]=useState([]),[caseId,setCaseId]=useState('');
  const [provider,setProvider]=useState('demo'),[mode,setMode]=useState('rag'),[report,setReport]=useState(null);
  const [suite,setSuite]=useState('reviewed');
  const [baseline,setBaseline]=useState(null),[selected,setSelected]=useState(''),[failedOnly,setFailedOnly]=useState(false);
  const [busy,setBusy]=useState(false),[error,setError]=useState('');
  useEffect(()=>{
    Promise.all([api('/admin/evaluation-cases'),api('/admin/evaluation-batches')])
      .then(([items,reports])=>{setCatalog(items);setHistory(reports);})
      .catch(e=>setError(e.message));
  },[]);
  function show(next) {
    setReport(next);
    setSelected(next.cases.find(item=>!item.passed)?.id||next.cases[0]?.id||'');
    setFailedOnly(false);
    if(baseline?.id===next.id)setBaseline(null);
  }
  async function run() {
    setBusy(true);setError('');
    try {
      const next=await api('/admin/evaluation-batches',{
        method:'POST',body:JSON.stringify({case_id:caseId||null,provider,knowledge_mode:mode,suite}),
      });
      setHistory(rows=>[next,...rows].slice(0,30));show(next);
    } catch(e) {setError(e.message);}
    finally {setBusy(false);}
  }
  async function load(id, compare=false) {
    setError('');
    if(!id) {if(compare)setBaseline(null);return;}
    try {
      const value=await api('/admin/evaluation-batches/'+encodeURIComponent(id));
      if(compare)setBaseline(value);
      else show(value);
    } catch(e) {setError(e.message);}
  }
  const visible=report?.cases.filter(item=>!failedOnly||!item.passed)||[];
  const available=(catalog?.cases||[]).filter(item=>suite==='all'||(item.source||'baseline')===suite);
  const current=visible.find(item=>item.id===selected)||visible[0];
  const previous=baseline&&current&&baseline.cases.find(item=>item.id===current.id);
  const changed=baseline&&report&&['provider','knowledge_mode','knowledge_version','dataset_hash'].some(key=>baseline[key]!==report[key]);
  return <div className="evaluation-workbench">
    <section className="panel compact-card">
      <h2>人工问题回归与基础检查</h2>
      <p className="muted">先在“运行记录与人工评审”确认正确预期，再加入人工回归集。基础10题只覆盖已有流程，100%不代表实际问题都正确。每题在独立测试库中运行，保留原始失败与本次重跑的对比。</p>
      <p className="muted">本地演示验证工程流程；真实百炼会消耗额度，并查询外部视频。修复Harness时应比较同一用例、模式和模型条件。</p>
      <div className="eval-controls">
        <label>用例来源<select value={suite} onChange={e=>{setSuite(e.target.value);setCaseId('');setReport(null);setBaseline(null);}} disabled={busy}><option value="reviewed">人工评审回归</option><option value="baseline">基础流程检查</option><option value="all">全部用例</option></select></label>
        <label>题集<select aria-label="题集" value={caseId} onChange={e=>setCaseId(e.target.value)} disabled={busy}>
          <option value="">全部 {available.length} 题</option>
          {available.map(item=><option value={item.id} key={item.id}>{item.source==='reviewed'?'人工 · ':'基础 · '}{item.label}</option>)}
        </select></label>
        <label>模型<select aria-label="模型" value={provider} onChange={e=>setProvider(e.target.value)} disabled={busy}>
          <option value="demo">本地演示</option><option value="bailian">真实百炼</option>
        </select></label>
        <label>资料库<select aria-label="资料库" value={mode} onChange={e=>setMode(e.target.value)} disabled={busy}>
          <option value="rag">RAG</option><option value="wiki">Wiki</option>
        </select></label>
        <button type="button" className="button primary" onClick={run} disabled={busy||!available.length}>{busy?'评测进行中…':caseId?'运行这一题':'运行整个题集'}</button>
      </div>
      {catalog&&!available.length&&<p role="status">当前没有人工回归用例。请先保存一条人工评审，再点击“核对复现条件并加入回归”。尚未收录的问题不会被基础题集自动发现。</p>}
      {error&&<p role="alert" className="alert">{error}</p>}
      {!!history.length&&<div className="eval-controls eval-history">
        <label>查看历史评测<select aria-label="查看历史评测" value={report?.id||''} onChange={e=>load(e.target.value)} disabled={busy}>
          <option value="">选择一次评测</option>
          {history.map(item=><option key={item.id} value={item.id}>{reportLabel(item)}</option>)}
        </select></label>
        {report&&<label>对比另一批<select aria-label="对比另一批" value={baseline?.id||''} onChange={e=>load(e.target.value,true)} disabled={busy}>
          <option value="">选择对比批次</option>
          {history.filter(item=>item.id!==report.id).map(item=><option key={item.id} value={item.id}>{reportLabel(item)}</option>)}
        </select></label>}
      </div>}
    </section>
    {report&&<>
      <section className="panel compact-card eval-report">
        <div className="section-head"><h2>通过 {report.passed_count} / {report.case_count} 题</h2><span>{report.provider==='demo'?'本地演示':'真实百炼'} · {report.knowledge_mode.toUpperCase()}</span></div>
        <p className="muted">题集 {report.dataset_version} · Agent {report.agent_version} · 知识库 {report.knowledge_version}</p>
        {report.source_counts?<p>人工问题 {report.source_counts.reviewed.passed}/{report.source_counts.reviewed.total} · 基础检查 {report.source_counts.baseline.passed}/{report.source_counts.baseline.total}。通过率仅针对本批已收录用例。</p>:<p className="muted">历史批次未区分用例来源。</p>}
        {report.knowledge_changed&&<p className="muted">本次运行期间知识库版本发生了变化。</p>}
        {baseline&&<p>对比批次通过 {baseline.passed_count} / {baseline.case_count} 题。{changed?' 模型、资料库版本或题集不同，请逐项对照。':''}</p>}
        <ScoreBreakdown report={report}/>
      </section>
      <div className="admin-columns evaluation-columns">
        <section className="panel run-list">
          <label className="eval-filter"><input type="checkbox" checked={failedOnly} onChange={e=>setFailedOnly(e.target.checked)}/> 只看失败用例</label>
          {visible.map(item=><button key={item.id} type="button" onClick={()=>setSelected(item.id)} className={current?.id===item.id?'selected':''}>
            <strong>{item.label}</strong><small>{item.passed?'通过':'失败'} · {item.run.message}</small>
          </button>)}
          {!visible.length&&<p className="muted">这批评测没有失败用例。</p>}
        </section>
        {current&&<section className="evaluation-stack">
          <div className="panel compact-card">
            <h2>{current.label}</h2>
            {current.original_result&&<div className="notice"><strong>原始运行：{current.original_result.passed?'通过':'失败'} → 当前重跑：{current.passed?'通过':'失败'}</strong><p>原始问题编号 {current.source_run_id}。历史记录保留，本次使用已确认的复现条件运行当前版本。</p></div>}
            <div className="eval-check-list">{current.checks.map(check=><details key={check.key} className="trace-step" open={check.passed?undefined:true}>
              <summary><strong>{check.key}</strong><span>{check.passed?'通过':'失败'}</span></summary>
              <dl><div><dt>期望</dt><dd><AnswerCell value={check.expected}/></dd></div><div><dt>实际</dt><dd><AnswerCell value={check.actual}/></dd></div>
              {previous&&<div><dt>对比批次</dt><dd><AnswerCell value={previous.checks.find(c=>c.key===check.key)?.actual}/></dd></div>}</dl>
              {current.original_result&&<dl><div><dt>原始运行</dt><dd><AnswerCell value={current.original_result.checks.find(c=>c.key===check.key)?.actual}/></dd></div></dl>}
            </details>)}</div>
            {current.comparison&&<RewriteComparison comparison={current.comparison}/>}
          </div>
          <div className="panel compact-card"><TraceTimeline key={current.run.run_id} run={current.run} checks={current.checks}/></div>
        </section>}
      </div>
    </>}
  </div>;
}

function reportLabel(item) {
  return new Date(item.created_at).toLocaleString('zh-CN')+' · '+item.provider+' · '+item.knowledge_mode.toUpperCase()+' · '+item.passed_count+'/'+item.case_count;
}
