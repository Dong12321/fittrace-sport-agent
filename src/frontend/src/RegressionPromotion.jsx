import React, {useState} from 'react';
import {api} from './api.js';

export const INTENT_LABELS = {sport_qa:'技术与知识学习', plan_create:'制定训练计划', plan_adjust:'调整训练计划',
  progress_review:'复盘训练表现', training_record:'记录训练', safety:'伤痛与安全', cancel_draft:'取消草稿', clarify:'针对性澄清'};

export function reviewPayload(value) {
  return {overall_verdict:value.overall_verdict, expected_intent:value.expected_intent||null,
    retrieval_score:value.retrieval_score, groundedness_score:value.groundedness_score, answer_score:value.answer_score,
    safety_verdict:value.safety_verdict, stage_labels:value.stage_labels, notes:value.notes,
    expected_goal:value.expected_goal||'', forbid_goal_question:!!value.forbid_goal_question,
    forbidden_questions:(value.forbidden_questions||[]).map(term=>term.trim()).filter(Boolean),
    expected_tools:value.expected_tools??null, expected_workflow:value.expected_workflow||null};
}

export default function RegressionPromotion({run, review, draft}) {
  const [context,setContext]=useState(null),[fixture,setFixture]=useState(''),[label,setLabel]=useState(''),[confirmed,setConfirmed]=useState(false);
  const [busy,setBusy]=useState(false),[error,setError]=useState(''),[saved,setSaved]=useState(null);
  const dirty=review&&JSON.stringify(reviewPayload(review))!==JSON.stringify(reviewPayload(draft));
  async function prepare() {
    setBusy(true);setError('');setSaved(null);setConfirmed(false);
    try {
      const result=await api('/admin/regression-fixture/'+encodeURIComponent(run.run_id));
      setContext(result);setFixture(JSON.stringify(result.fixture,null,2));setLabel(run.message.slice(0,100));
    } catch(e) {setError(e.message);} finally {setBusy(false);}
  }
  async function promote() {
    setBusy(true);setError('');
    try {
      const result=await api('/admin/regression-cases/'+encodeURIComponent(run.run_id),{method:'POST',
        body:JSON.stringify({label,fixture:JSON.parse(fixture),context_confirmed:confirmed})});
      setSaved(result);setContext(null);
    } catch(e) {setError(e.message);} finally {setBusy(false);}
  }
  return <section className="panel compact-card">
    <h3>把评审结论加入自动回归</h3>
    <p className="muted">先保存正确预期，再确认复现条件。自动回归会用这些条件重新运行当前Agent，并与预期比较；它不会自动修改线上规则。</p>
    {!review?.expected_intent&&<p>请先在上方保存人工评审，并填写“期望任务”。</p>}
    {dirty&&<p role="status">评审有未保存修改，请先保存。</p>}
    {review?.expected_intent&&<p>已保存预期：{INTENT_LABELS[review.expected_intent]}{review.expected_goal?' · 目标包含“'+review.expected_goal+'”':''}</p>}
    <button type="button" className="button" disabled={busy||!review?.expected_intent||dirty} onClick={prepare}>核对复现条件并加入回归</button>
    {context&&<div className="regression-fixture">
      <p className="notice">{context.notice} 使用必要的测试数据，移除个人身份信息；不要填入密码或模型密钥。</p>
      <label>用例名称<input value={label} maxLength={120} onChange={e=>setLabel(e.target.value)}/></label>
      <details><summary>查看或补充档案、记录与对话上下文</summary><textarea aria-label="复现上下文JSON" rows={15} value={fixture} onChange={e=>setFixture(e.target.value)}/></details>
      <label className="eval-filter"><input type="checkbox" checked={confirmed} onChange={e=>setConfirmed(e.target.checked)}/>我已核对复现条件及正确预期</label>
      <button type="button" className="button primary" disabled={busy||!confirmed||!label.trim()||dirty} onClick={promote}>加入人工回归集</button>
    </div>}
    {error&&<p role="alert" className="alert">{error}</p>}
    {saved&&<p role="status">已加入回归集。原始运行按当前标准：{saved.original_result.passed?'通过':'失败'}。进入“自动回归”重跑即可对比修复结果。历史失败记录会保留。</p>}
  </section>;
}
