import React from 'react';
import {statusLabel, taskLabel} from './conversation.js';
import {TrainingTool} from './TrainingTool.jsx';
import PlanWorkflow from './PlanWorkflow.jsx';
import ChatTools from './ChatTools.jsx';

export function Welcome({recent, active, topic, busy, preset}) {
  const actions = [
    recent?.exercises?.length ? '照上回的来，今天只有二十分钟，练完吃啥？' : '今天只有二十分钟，帮我安排训练和晚餐',
    recent ? '我上次练了什么？' : '我档案里写的目标是什么？',
    active ? '我现在的训练计划是什么？' : '教我' + topic + '的动作要领',
  ];
  return <div className="welcome chat-welcome">
    <h2>今天想怎么练？</h2>
    <p className="conversation-context">
      {recent ? <>上次训练 <strong>{recent.minutes} 分钟</strong>，难度 {recent.difficulty}/10。</> :
        '查档案、排训练、搭配晚餐，直接说就行。'}
    </p>
    <div className="prompts">{actions.map(question =>
      <button type="button" disabled={busy} key={question} onClick={() => preset(question)}>
        {question}<span aria-hidden="true">↗</span>
      </button>)}
    </div>
  </div>;
}

export function TaskSummary({tasks = []}) {
  const visible = tasks.filter(t => taskLabel[t.kind] && statusLabel[t.status]);
  if (visible.length < 2 && visible[0]?.status !== 'failed') return null;
  return <div className="reply-status" aria-label="分项结果">
    {visible.map(({kind, status, meal}, index) =>
      <span key={kind + index} data-status={status}>{({breakfast:'早餐', lunch:'午餐', dinner:'晚餐'})[meal] || taskLabel[kind]} · {statusLabel[status]}</span>)}
  </div>;
}

function DraftCard({draft, confirm, busy}) {
  return <section className="inline-draft chat-tool-card" aria-label="本次训练草稿">
    <div className="section-head"><h3>待确认的训练</h3><strong>{draft.total_minutes} 分钟</strong></div>
    {draft.blocks.map((block, index) =>
      <details key={index}>
        <summary><span>{block.name}</span><b>{block.minutes} 分钟</b></summary>
        <p>{block.instructions}</p>
      </details>)}
    <div className="draft-controls">
      <button type="button" className="button primary" disabled={busy} onClick={() => confirm(draft)}>确认采用这份计划</button>
      <span>也可以直接说想改哪里</span>
    </div>
  </section>;
}

export function ReplyTools({message, draft, confirm, send, resolveTool, busy, openGrowth, openProfile}) {
  const {tool, runId, workflow, draftId, rule} = message;
  return <>
    {draft && draftId === draft.id && <DraftCard draft={draft} confirm={confirm} busy={busy}/>}
    <ChatTools items={message.toolResults} onGrowth={openGrowth}/>
    {tool && <TrainingTool key={JSON.stringify([runId, tool.minutes, tool.difficulty, tool.notes])}
      item={tool} busy={busy} onResolve={(decision, values) => resolveTool(runId, decision, values)}/>}
    {rule && <div className="draft-controls" aria-label="确认个人规则">
      <button type="button" disabled={busy} className="button primary" onClick={() => send('确认保存规则')}>确认保存规则</button>
      <button type="button" disabled={busy} className="button secondary" onClick={() => send('取消这条规则')}>放弃修改</button>
    </div>}
    <PlanWorkflow workflow={workflow} onProfile={openProfile}/>
  </>;
}
