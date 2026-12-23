// Render the server's choices locally. Only a final tap submits values.
function makeSheet(run, previous) {
  if (!run || !run.interaction) return null;
  if (previous && previous.id === run.run_id) return previous;
  const rec = run.interaction.recommendation;
  const sheet = { ...run.interaction, id: run.run_id, open: false, fields: [],
    view: rec ? 'quick' : 'full', canReset: !!rec && !!Object.keys(rec.defaults).length };
  for (const field of run.interaction.fields || []) {
    const preset = sheet.initial && sheet.initial[field.key];
    const range = field.type === 'number' ? Array.from({ length: field.max - field.min + 1 }, (_, i) => field.min + i) : [];
    sheet.fields.push({ ...field, range, position: Math.max(0, range.indexOf(preset)),
      value: range.length && preset ? String(preset) : '', customText: '', customOpen: false,
      expanded: !!sheet.initial, items: field.options.map(label => ({ label, on: [].concat(preset).includes(label) })) });
  }
  return switchView(sheet, sheet.view, true);
}

function switchView(sheet, view, reset = false) {
  const rec = sheet.recommendation;
  sheet.view = view;
  sheet.index = 0;
  sheet.compact = view === 'quick';
  sheet.general = !!rec && rec.optional.length > 0 && view !== 'full';
  sheet.canEdit = !!rec && rec.pending.length < sheet.fields.length;
  for (const f of sheet.fields) {
    f.show = sheet.compact ? rec.pending.includes(f.key) : view === 'full' || !rec.optional.includes(f.key);
    if (!reset || !rec || rec.defaults[f.key] === undefined) continue;
    const selected = [].concat(rec.defaults[f.key]);
    f.items.forEach(item => { item.on = selected.includes(item.label); });
    f.customOpen = false;
    f.customText = '';
  }
  return refreshSheet(sheet);
}

function refreshSheet(sheet) {
  const fields = sheet.fields.filter(f => f.show);
  const pages = [];
  const body = f => ['age', 'weight_kg', 'height_cm'].includes(f.key);
  for (const f of fields) {
    const prev = pages[pages.length - 1];
    if (prev && body(f) && body(prev[0])) prev.push(f);
    else pages.push([f]);
  }
  const count = sheet.compact ? pages.length : 1;
  const index = Math.max(0, Math.min(sheet.index, count - 1));
  const page = sheet.compact ? pages[index] || [] : fields;
  const only = sheet.compact && page.length === 1 && page[0];
  const direct = only && (only.key === 'injury_status' || (only.key === 'restrictions' && !sheet.foodChoices)) ? only.key : '';
  const heading = direct === 'injury_status' ? '目前有不适或医嘱限制吗？'
    : direct === 'restrictions' ? '有食物过敏或忌口吗？'
    : only && only.key === 'restrictions' ? '有哪些过敏或忌口？'
    : only && only.key === 'activity' ? '平时的活动量怎么样？'
    : sheet.compact && page.length > 1 ? '确认身体数据' : (only && only.label) || sheet.title;
  const values = {};
  let remaining = 0;
  for (const f of sheet.fields) {
    f.onPage = page.includes(f);
    if (!f.show) continue;
    const picks = f.items.filter(v => v.on).map(v => v.label);
    if (f.customOpen && f.customText.trim()) picks.push(f.customText.trim());
    if (f.type === 'number') {
      const n = Number(f.value);
      if (f.value !== '' && Number.isFinite(n) && n >= f.min && n <= f.max &&
          (f.step === 1 ? Number.isInteger(n) : Number.isInteger(n * 10))) values[f.key] = n;
    } else if (picks.length) values[f.key] = f.type === 'many' ? picks : picks[0];
    if (!f.optional && values[f.key] === undefined) remaining++;
  }
  const risk = values.injury_status === '有伤痛或医嘱限制';
  const unchanged = !!sheet.initial && fields.every(f => JSON.stringify(values[f.key]) === JSON.stringify(sheet.initial[f.key]));
  const next = index + 1 < count;
  const blocked = !risk && (unchanged || (next ? page.some(f => !f.optional && values[f.key] === undefined) : remaining > 0));
  const button = risk ? '查看安全提示' : next ? '下一项' : remaining ? '还需确认 ' + remaining + ' 项' : sheet.submit;
  const refine = sheet.general && (!sheet.compact || count === 1);
  return { ...sheet, index, count, next, direct, heading, unchanged, blocked, button, refine,
    single: !!only, remaining: risk ? 0 : remaining, values: risk ? {injury_status: values.injury_status} : values };
}

// Changing a step is a local action. No intermediate answer is sent to chat.
function advance(sheet, option) {
  if (sheet.direct) {
    if (![0, 1].includes(option)) return { sheet };
    const i = sheet.fields.findIndex(f => f.key === sheet.direct);
    const f = sheet.fields[i];
    for (const item of f.items) item.on = false;
    sheet = change(sheet, { field:i, item:option });
  }
  if (sheet.blocked) return { sheet };
  if (sheet.next && sheet.values.injury_status !== '有伤痛或医嘱限制') {
    return { sheet: refreshSheet({...sheet, index: sheet.index + 1}) };
  }
  return { sheet, values:sheet.values };
}

function change(sheet, dataset, input) {
  const f = sheet.fields[Number(dataset.field)];
  const other = dataset.item === 'other';
  const item = f.items[Number(dataset.item)];
  if (f.type === 'number') {
    f.value = input !== undefined ? input : String(item.label);
    f.position = Math.max(0, f.range.indexOf(Math.round(Number(f.value))));
    f.items.forEach(v => { v.on = Number(f.value) === v.label; });
  } else if (input !== undefined) {
    f.customText = input;
  } else {
    const exclusive = v => (f.exclusive || []).includes(v.label);
    const single = f.type === 'one' || (!other && exclusive(item));
    if (other) {
      f.customOpen = !f.customOpen;
    } else if (single) f.customOpen = false;
    f.items.forEach(v => {
      if (item === v) v.on = !v.on || (!f.optional && f.type === 'one');
      else if (single || exclusive(v)) v.on = false;
    });
  }
  return refreshSheet(sheet);
}

function visibleRuns(runs) {
  const replaced = new Set(runs.map(r => r.continuation_of).filter(Boolean));
  const revised = new Set(runs.map(r => r.draft_plan && r.draft_plan.revision_of).filter(Boolean));
  const views = [], chains = new Map(), shown = new Set();
  for (const run of [...runs].reverse()) {
    const chain = chains.get(run.continuation_of) || run.run_id;
    chains.set(run.run_id, chain);
    const answered = replaced.has(run.run_id);
    const latest = runs[0] === run;
    const view = {...run, showSheet: latest && !!run.interaction};
    if (run.interaction) view.answer = run.other_answer || '';
    if (run.card_answer != null) view.answer = run.card_answer;
    if (run.draft_plan && revised.has(run.draft_plan.id)) {
      view.answer = '';
      view.draft_plan = null;
    }
    view.tool_results = (run.tool_results || []).filter(t =>
      !(t.name === 'get_training_trend' && t.result && t.result.status === 'ambiguous' && (run.interaction || answered || latest)));
    const hasTools = view.tool_results.some(t => ['get_training_trend','suggest_training_meal','search_tutorial_videos'].includes(t.name));
    if (answered && !view.answer && !hasTools && !view.draft_plan && !run.tool_action) continue;
    view.message = shown.has(chain) ? '' : run.display_message || run.message || '';
    shown.add(chain);
    views.push(view);
  }
  return views.reverse();
}
module.exports = { makeSheet, change, visibleRuns, switchView, refreshSheet, advance };

// Use text nodes only. Streaming and saved replies may contain Markdown.
module.exports.paragraphs = function paragraphs(answer) {
  return String(answer || '').split(/\r?\n/).filter(s => s.trim() && !/^\s*\|?[\s:|-]*-{3}[\s:|-]*$/.test(s)).map(line => {
    const style = /^#{1,6}\s/.test(line) ? 'subtitle-line' : /^>/.test(line) ? 'quote' :
      /^\|.+\|$/.test(line) ? 'table-line' : '';
    const clean = line.replace(/^#{1,6}\s+|^>\s*/, '').replace(/^[-*]\s+/, '• ')
      .replace(/^\||\|$/g, '').replace(/\s*\|\s*/g, '　·　').replace(/\x60([^\x60]+)\x60/g, '$1');
    const parts = clean.split(/(\*\*[^*]+\*\*)/g).filter(Boolean).map(text => {
      const bold = /^\*\*[^*]+\*\*$/.test(text);
      return {bold, text: bold ? text.slice(2,-2) : text};
    });
    return {style, parts};
  });
};
