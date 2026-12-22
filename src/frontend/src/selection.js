export function togglePick(field, current, option) {
  if (field.type !== 'many') return field.optional && current === option ? undefined : option;
  const items = current || [];
  if (items.includes(option)) return items.filter(v => v !== option);
  if (field.exclusive.includes(option)) return [option];
  return [...items.filter(v => !field.exclusive.includes(v)), option];
}

export function selectionState(spec, values) {
  const payload = {};
  let remaining = 0;
  for (const field of spec.fields) {
    const value = values[field.key];
    if (field.key === 'injury_status' && value === '有伤痛或医嘱限制') {
      return {risk: true, complete: true, remaining: 0, payload: {injury_status: value}};
    }
    const valid = field.type === 'number'
      ? Number.isFinite(value) && value >= field.min && value <= field.max &&
        (field.step === 1 ? Number.isInteger(value) : Math.round(value * 10) === value * 10)
      : field.type === 'many' ? !!value?.length && value.every(v => v.trim()) : !!value?.trim();
    if (valid) payload[field.key] = value;
    else if (!field.optional) remaining++;
  }
  return {payload, remaining, complete: !remaining, risk: false};
}

const measurements = new Set(['age', 'height_cm', 'weight_kg']);

// Keep personal answers on the device until the final choice. The server still
// validates the whole payload against the original, account-scoped request.
export function promptStep(spec, view, index, values, showFoods) {
  const rec = spec.recommendation;
  const quick = view === 'quick';
  const fields = (spec.fields || []).filter(f => quick ? rec.pending.includes(f.key)
    : view === 'full' || !rec.optional.includes(f.key));
  const steps = [];
  for (const field of fields) {
    const group = steps.at(-1);
    if (quick && measurements.has(field.key) && group && measurements.has(group[0].key)) group.push(field);
    else steps.push([field]);
  }
  const count = quick ? steps.length : 1;
  const position = Math.max(0, Math.min(index, count - 1));
  const current = quick ? steps[position] || [] : fields;
  const only = quick && current.length === 1 ? current[0] : null;
  const direct = only && (only.key === 'injury_status' || (only.key === 'restrictions' && !showFoods)) ? only.key : '';
  const title = direct === 'injury_status' ? '现在有伤痛或医嘱限制吗？'
    : direct === 'restrictions' ? '有食物过敏或忌口吗？'
    : only?.key === 'restrictions' ? '有哪些过敏或忌口？'
    : only?.key === 'activity' ? '平时的活动量怎么样？'
    : quick && current.length > 1 ? '确认身体数据' : only?.label || spec.title;
  return {fields, current, count, position, title, direct, only,
    next: position + 1 < count, stepComplete: selectionState({fields: current}, values).complete,
    ...selectionState({fields}, values)};
}

export function advancePrompt(step, values, answer = {}) {
  const updated = {...values, ...answer};
  const state = selectionState(step, updated);
  if (state.risk) return {payload: state.payload};
  if (!selectionState({fields: step.current}, updated).complete) return {index: step.position};
  if (step.next) return {index: step.position + 1};
  if (state.complete) return {payload: state.payload};
  return {index: step.position};
}
