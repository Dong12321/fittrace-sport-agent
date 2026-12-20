// Restoring a chat, switching knowledge bases and displaying a new answer share this projection.
export function conversationState(state, mode) {
  const sport = state.profile.sport;
  const allRuns = Array.isArray(state.runs) ? state.runs : [];
  const runs = allRuns.filter(r => r.sport === sport && (r.knowledge_mode || 'rag') === mode);
  const active = state.active_plan?.sport === sport ? state.active_plan : null;
  const lastPlan = runs.find(r => r.draft_plan || r.intent === 'cancel_draft' || r.applied_plan_id
    || (r.workflow?.kind === 'training' && r.workflow.status === 'waiting_information'));
  const candidate = lastPlan?.draft_plan;
  const draft = candidate?.base_version === (active?.version ?? 0)
    && !allRuns.some(r => r.draft_plan?.revision_of === candidate.id) ? candidate : null;
  const latest = runs[0];
  const resolvedByChat = new Set(runs.map(r => r.record_reply_to).filter(Boolean));
  const messages = runs.slice().reverse().flatMap(run => {
    const hasReceipt = resolvedByChat.has(run.run_id);
    const text = hasReceipt ? run.proposal_answer || run.answer : run.answer;
    const tasks = hasReceipt ? run.tasks?.filter(t => t.kind !== 'record') : run.tasks;
    return [
      {role: 'user', text: run.message || ''},
      {role: 'agent', text: text || '', evidence: run.evidence, runId: run.run_id,
       tool: hasReceipt ? undefined : run.tool_action, toolResults: run.tool_results, workflow: run.workflow, tasks,
       draftId: run.draft_plan?.id, rule: run.run_id === latest?.pending_rule ? run.rule_proposal : null},
    ];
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
