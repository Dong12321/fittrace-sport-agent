// Restoring a chat, switching knowledge bases and displaying a new answer share this projection.
export function conversationState(state, mode) {
  const sport = state.profile.sport;
  const allRuns = Array.isArray(state.runs) ? state.runs : [];
  const runs = allRuns.filter(r => r.sport === sport
    && (!state.thread_id || (r.thread_id || 'legacy') === state.thread_id)
    && (r.knowledge_mode || 'rag') === mode
    && !(r.continuation_of && r.status === 'failed'));
  const answered = new Set(runs.map(r => r.continuation_of).filter(Boolean));
  const ids = new Set(runs.map(r => r.run_id));
  const revised = new Set(runs.map(r => r.draft_plan?.revision_of).filter(Boolean));
  const active = state.active_plan?.sport === sport ? state.active_plan : null;
  const lastPlan = runs.find(r => r.draft_plan || r.intent === 'safety' || r.intent === 'cancel_draft' || r.applied_plan_id
    || (r.workflow?.kind === 'training' && r.workflow.status === 'waiting_information'));
  const candidate = lastPlan?.draft_plan;
  const draft = candidate?.base_version === (active?.version ?? 0)
    && !allRuns.some(r => r.draft_plan?.revision_of === candidate.id) ? candidate : null;
  const latest = runs[0];
  const resolvedByChat = new Set(runs.map(r => r.record_reply_to).filter(Boolean));
  const messages = runs.slice().reverse().flatMap(run => {
    const hasReceipt = resolvedByChat.has(run.run_id);
    const related = answered.has(run.run_id);
    const interaction = latest === run ? run.interaction : null;
    const retired = !!run.interaction && !interaction;
    const superseded = revised.has(run.draft_plan?.id);
    const adopted = !!active && active.id === run.draft_plan?.id;
    const rawText = superseded ? '' : hasReceipt ? run.proposal_answer || run.answer :
      run.card_answer ?? (run.interaction ? (run.other_answer ?? '') : run.answer);
    const text = adopted ? (rawText || '').replace(/[^。！\n]*(?:尚未生效|确认后生效|确认后只对这份计划生效)[^。！\n]*[。！]?/g, '').trim() : rawText;
    const tasks = run.tasks?.filter(t => !(hasReceipt && t.kind === 'record')
      && !(superseded && t.kind === 'plan') && !((related || retired) && t.status === 'waiting_information'))
      .map(t => adopted && t.kind === 'plan' ? {...t, status:'confirmed'} : t);
    const rows = [];
    if (!run.continuation_of || !ids.has(run.continuation_of)) {
      rows.push({role: 'user', text: run.display_message || run.message || ''});
    }
    // A completed sheet replaces its placeholder, not a parallel meal, read or record receipt.
    const tools = run.tool_results?.filter(t => !((related || retired) && t.name === 'get_training_trend' && t.result?.status === 'ambiguous'));
    const hasCard = tools?.some(t => ['suggest_training_meal', 'get_training_trend', 'search_tutorial_videos'].includes(t.name));
    if ((related || retired) && !hasCard && !text && (!run.draft_plan || superseded) && !run.tool_action &&
        (!run.rule_proposal || run.interaction?.type === 'rule')) return rows;
    rows.push({role: 'agent', text: text || '', evidence: run.evidence, runId: run.run_id, interaction,
      tool: hasReceipt ? undefined : run.tool_action, toolResults: tools, workflow: run.workflow, tasks,
      adjustment: latest === run && draft && run.draft_plan?.id === draft.id && !interaction ? run.adjustment : null,
      draftId: superseded ? null : run.draft_plan?.id, rule: run.run_id === latest?.pending_rule && !run.interaction ? run.rule_proposal : null});
    return rows;
  });
  return {messages, draft, replyTo: latest?.run_id ?? ''};
}

export const taskLabel = {
  profile: '档案', equipment: '装备', history: '训练记录', current_plan: '当前计划', plan: '训练计划',
  meal: '配餐', trend: '趋势', video: '教学视频', record: '训练打卡', rule: '个人规则',
  nutrition: '饮食计划', progress_review: '复盘', sport_qa: '解答', scope: '他人资料',
};

export const statusLabel = {
  partial: '部分完成',
  ok: '已完成', draft: '待确认', pending: '待确认', preview: '搜索入口', confirmed: '已确认',
  failed: '失败', blocked: '未执行', empty: '暂无记录', waiting_information: '待补充', cancelled: '已取消',
};

// Only the conversation head owns the controls above the composer.
export function composerPrompt(messages, plan) {
  const last = messages.at(-1);
  if (last?.role !== 'agent' || !last.runId) return null;
  const {runId, interaction, adjustment, tool} = last;
  if (interaction) return {runId, spec: interaction};
  if (adjustment && plan?.status !== 'active' && plan?.id === last.draftId) {
    return {runId, spec: adjustment};
  }
  if (tool?.status === 'pending') return {runId, spec: {type: 'record', title: '确认训练记录', tool}};
  return null;
}
