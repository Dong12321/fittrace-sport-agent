const SPORTS = { fitness: '健身', badminton: '羽毛球', basketball: '篮球' };
const date = (value) => value ? new Date(value).toLocaleString() : '';
function documents(evidence = []) {
  const seen = new Set();
  return evidence.filter((e) => {
    const id = e.parent_id || e.id.split('::')[0];
    if (seen.has(id)) return false;
    seen.add(id); return true;
  }).map(e => ({ ...e, documentId: e.parent_id || e.id.split('::')[0], displayTitle: e.parent_title || e.title }));
}
function runView(run) {
  return { ...run, dateText: date(run.created_at), sources: documents(run.evidence),
    tools: (run.tool_results || []).filter(t => ['get_training_trend', 'search_tutorial_videos', 'suggest_training_meal'].includes(t.name)).map((t, i) => ({ ...t, key: i,
      title: { get_training_trend: '训练趋势', search_tutorial_videos: '教学视频', suggest_training_meal: '饮食搭配' }[t.name],
      result: t.result || {},
      groups: ((t.result || {}).groups || []).map(g => ({ label: g.label, text: (g.foods || []).join(' 或 ') })) })) };
}
function recordView(record) {
  return { ...record, dateText: date(record.created_at), score: record.feedback && record.feedback.score,
    painText: { none: '无不适', discomfort: '有不适', injury: '有受伤' }[record.pain] || '',
    exerciseText: (record.exercises || []).map(e => e.name + '：' + e.sets.map(s => `${s.weight_kg}kg × ${s.reps}${s.warmup ? '（热身）' : ''}`).join('、')).join('\n') };
}
function number(value, label, min, max, integer = false) {
  if (String(value).trim() === '' || value === null || !Number.isFinite(Number(value))) throw new Error('请填写' + label);
  const n = Number(value);
  if (n < min || n > max || (integer && !Number.isInteger(n))) throw new Error(label + '应为' + min + '–' + max + (integer ? '的整数' : ''));
  return n;
}
module.exports = { SPORTS, date, documents, runView, recordView, number };
