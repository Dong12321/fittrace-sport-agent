import React, {useState} from 'react';
import {api} from './api.js';

export const traceLabels = {
  stream_stop:'生成中断', understand:'理解目标与任务', teaching_fallback:'返回已核对的教学要点',
  generation_repair:'校验反馈修正', loop_guard:'重复与越权拦截', intake_reply:'追问缺失条件',
  intent:'意图识别', context:'读取训练数据', mcp_context:'读取训练数据', mcp_tool:'MCP 读工具',
  rewrite:'问题重写', retrieve:'分类召回与融合', rerank:'候选重排', wiki_lookup:'Wiki 检索', wiki_retrieve:'Wiki 命中与关联扩展',
  retrieve_context:'组装参考资料', tools:'工具路由', tool_select:'选择工具', tool_call:'调用工具',
  generate:'生成回答', model_attempt:'模型尝试', tool_model:'工具模型尝试', validate:'业务约束校验', persist:'保存运行记录',
  tool_interrupt:'等待用户确认', tool_execute:'写入训练记录', tool_cancel:'取消写入',
  tool_delivery:'确认请求传输', skip_retrieval:'跳过检索',
  workflow:'需求收集', agent_loop:'工具循环', loop_decision:'工具循环决策', loop_stop:'工具循环结束',
};

const statuses = {ok:'已完成', error:'失败', pending:'待确认', skipped:'跳过', cancelled:'已取消', warning:'有异常', timeout:'超时'};
const toolNames = {get_profile:'读取档案', get_training_history:'读取训练历史', get_current_plan:'读取当前计划',
  get_training_trend:'查看训练趋势', search_tutorial_videos:'查找教学视频',
  suggest_training_meal:'搭配训练餐', prepare_training_plan:'准备训练计划'};

function JsonValue({value}) {
  if (value == null) return <span>—</span>;
  return typeof value === 'object' ? <pre>{JSON.stringify(value,null,2)}</pre> : <span>{String(value)}</span>;
}

export function RewriteComparison({comparison}) {
  return <div className="rewrite-comparison">
    {[['original','用原问检索'], ['rewritten','用重写查询检索']].map(([key,label]) => {
      const data = comparison[key];
      return <section key={key}>
        <h4>{label}</h4><p>{data.query}</p>
        {comparison.target_ids.length > 0 && <strong>目标资料 {data.first_hit == null ? '未命中' : '第 ' + data.first_hit + ' 位'}</strong>}
        {data.results.length ? <ol>{data.results.map(item => <li key={item.id}>
          <span>{item.title}</span><small>{Number(item.score).toFixed(3)}</small>
        </li>)}</ol> : <p>没有检索结果</p>}
      </section>;
    })}
  </div>;
}

export function TraceTimeline({run, checks=[], allowCompare=false, reviewLabels={}}) {
  const [comparison,setComparison]=useState(null),[pending,setPending]=useState(false),[error,setError]=useState('');
  const metrics=run.trace_meta?.stream;
  const steps=run.trace || [];
  const available=steps.filter(step=>Number.isFinite(step.start_ms) && Number.isFinite(step.end_ms));
  const first=available.length ? Math.min(run.trace_meta?.start_ms ?? Infinity,...available.map(step=>step.start_ms)) : 0;
  const last=available.length ? Math.max(...available.map(step=>step.end_ms)) : 0;
  const span=Math.max(1,last-first);
  const byId=new Map(steps.filter(step=>step.span_id).map(step=>[step.span_id,step]));
  const rewrite=steps.find(step=>step.node==='rewrite')?.output?.retrieval_query;
  const queryUsed=steps.find(step=>['retrieve_context','wiki_lookup'].includes(step.node))?.input?.query;
  const waiting=steps.find(step=>step.node==='tool_interrupt');
  const decision=steps.find(step=>['tool_cancel','tool_execute'].includes(step.node));
  const waitMs=waiting?.end_ms!=null&&decision?.start_ms!=null ? Math.max(0,decision.start_ms-waiting.end_ms) : null;

  async function compare() {
    setPending(true);setError('');
    try {
      setComparison(await api('/admin/compare-rewrite',{
        method:'POST',body:JSON.stringify({original:run.message, rewritten:rewrite, sport:run.sport, knowledge_mode:run.knowledge_mode||'rag'}),
      }));
    } catch (e) {
      setError(e.message);
    } finally {
      setPending(false);
    }
  }

  return <>
    <div className="section-head"><h2>执行时间线</h2>{available.length>0&&<small className="muted">{(span/1000).toFixed(2)} 秒跨度</small>}</div>
    {metrics&&<div className="stream-metrics">
      <span>首字延迟 {metrics.ttft_ms==null?'无增量正文':metrics.ttft_ms+' ms'}</span>
      <span>输出速度 {metrics.chars_per_second==null?'—':metrics.chars_per_second+' 字/秒'}</span>
      <span>总耗时 {(metrics.duration_ms/1000).toFixed(2)} 秒</span>
      <span>中断 {metrics.interruptions} 次{metrics.status==='cancelled'?'（停止或断开）':''}</span>
    </div>}
    <p className="muted">执行完成表示节点正常返回；评测结论单独标注，用来判断业务处理是否正确。</p>
    {available.length===0&&<p className="muted">这条历史记录只保存了步骤顺序和部分耗时。</p>}
    <p className="muted trace-request">{run.message}</p>
    {waitMs!=null&&<p className="muted">用户确认等待 {(waitMs/1000).toFixed(2)} 秒</p>}
    <div className="trace-timeline">
      {steps.map((step,index) => {
        let depth=0,parent=byId.get(step.parent_span_id);
        while(parent&&depth<6){depth++;parent=byId.get(parent.parent_span_id);}
        const timed=Number.isFinite(step.start_ms)&&Number.isFinite(step.end_ms);
        const start=timed?(step.start_ms-first)/span*100:0, width=timed?Math.max(0.6,(step.end_ms-step.start_ms)/span*100):0;
        const tool=toolNames[step.input?.tool], checkRows=checks.filter(c=>c.stage===step.node);
        const status=step.status||'ok';
        const reviewed=reviewLabels[step.span_id]||reviewLabels[step.node];
        const verdict=reviewed||(checkRows.length?(checkRows.every(c=>c.passed)?'pass':'fail'):null);
        const qualityText=reviewed?(verdict==='fail'?'人工评审失败':verdict==='pass'?'人工评审通过':'评测不适用'):
          checkRows.length?(verdict==='pass'?'自动检查通过':'自动检查失败'):'暂无质量结论';
        return <details className="timeline-step" key={step.span_id||index} data-status={status}>
          <summary>
            <span className="timeline-title" style={{paddingInlineStart:depth*12}}><strong>{tool||traceLabels[step.node]||step.node}</strong>
            {(step.node==='model_attempt'||step.node==='tool_model')&&<small>{step.summary}</small>}</span>
            <span className="timeline-track" aria-hidden="true">{timed&&<i style={{left:start+'%',width:Math.min(width,100-start)+'%'}}/>}</span>
            <span className="timeline-status">执行：{statuses[status]||status}{step.duration_ms!=null&&<small>{Math.round(step.duration_ms)} ms</small>}<small className="quality-label" data-verdict={verdict}>{qualityText}</small></span>
          </summary>
          <div className="timeline-detail">
            <p>{step.summary}</p>
            {step.node==='rewrite'&&<dl className="query-detail">
              <div><dt>用户原问</dt><dd>{step.input?.original_query||run.message}</dd></div>
              <div><dt>重写查询</dt><dd>{step.output?.retrieval_query||'—'}</dd></div>
              <div><dt>实送检索</dt><dd>{queryUsed||'本轮未检索'}</dd></div>
            </dl>}
            {checkRows.length>0&&<ul>{checkRows.map(c=><li key={c.key}>{c.passed?'通过':'失败'} · {c.key}</li>)}</ul>}
            {(step.input||step.output)&&<div className="trace-values"><div><h4>输入</h4><JsonValue value={step.input}/></div><div><h4>输出</h4><JsonValue value={step.output}/></div></div>}
          </div>
        </details>;
      })}
    </div>
    {allowCompare&&rewrite&&run.sport&&<section className="trace-query">
      <button type="button" className="button secondary" disabled={pending} onClick={compare}>{pending?'正在对照…':'用当前知识库对照原问与重写'}</button>
      {error&&<p role="alert">{error}</p>}{comparison&&<RewriteComparison comparison={comparison}/>}
    </section>}
    <details className="trace-step"><summary><strong>回答与参考资料</strong></summary><p>{run.answer}</p>
      <ul>{(run.evidence||[]).map(item=><li key={item.id}>{item.title}{item.revision?' · 版本 '+item.revision:''}</li>)}</ul>
    </details>
  </>;
}
