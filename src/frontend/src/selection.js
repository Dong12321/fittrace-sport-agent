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
