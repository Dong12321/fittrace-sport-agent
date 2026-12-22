const api = require('../../lib/api');
const pick = require('../../lib/selection');
const { SPORTS, runView, number } = require('../../lib/format');
Page({
  data: { connected: false, runs: [], text: '', busy: false, error: '', profile: {}, active: null,
    sheet: null, logTimes: [15, 20, 30, 45, 60], logScores: [1,2,3,4,5,6,7,8,9,10],
    sport: '', provider: 'bailian', mode: 'rag', pendingId: '', toolMinutes: '', toolDifficulty: '', toolNotes: '', editingLog: false },
  onShow() { this.refresh(); },
  onPullDownRefresh() { this.refresh().finally(() => wx.stopPullDownRefresh()); },
  connect() { wx.switchTab({ url: '/pages/profile/index' }); },
  input(e) { this.setData({ [e.currentTarget.dataset.field || 'text']: e.detail.value }); },
  showRuns(scope) {
    this._scope = scope;
    const runs = pick.visibleRuns(scope).reverse().map(runView);
    for (const item of runs) {
      if (this.data.active && item.draft_plan && item.draft_plan.id === this.data.active.id) {
        item.answer = (item.answer || '').replace(/[^。！\n]*(?:尚未生效|确认后生效|确认后只对这份计划生效)[^。！\n]*[。！]?/g, '').trim();
      }
    }
    const head = scope[0];
    const editor = head && head.adjustment && !head.interaction && (!this.data.active || this.data.active.id !== head.draft_plan.id);
    const sheet = pick.makeSheet(editor ? {...head, interaction: head.adjustment} : head, this.data.sheet);
    const pending = scope.find(r => r.tool_action && r.tool_action.status === 'pending');
    const same = pending && pending.run_id === this.data.pendingId;
    this.setData({ runs, sheet, pendingId: pending ? pending.run_id : '',
      ...(same ? {} : { editingLog: false,
      toolMinutes: pending && pending.tool_action.minutes || '',
      toolDifficulty: pending && pending.tool_action.difficulty || '', toolNotes: pending && pending.tool_action.notes || '' }) });
  },
  async refresh() {
    if (this.data.busy) return;
    if (this._session !== api.token()) {
      this._session = api.token();
      this._scope = [];
      this.setData({ connected: false, runs: [], active: null, sheet: null, profile: {}, text: '', pendingId: '', toolNotes: '' });
    }
    if (!api.token()) return this.setData({ connected: false, runs: [], active: null, sheet: null });
    try {
      const mode = this.data.mode;
      const state = await api.call('/state');
      if (mode !== this.data.mode || this.data.busy) return;
      const scope = (state.runs || []).filter(r => r.sport === state.profile.sport && (r.knowledge_mode || 'rag') === this.data.mode
        && !(r.continuation_of && r.status === 'failed'));
      this.setData({ connected: true, profile: state.profile, active: state.active_plan, sport: SPORTS[state.profile.sport], error: '' });
      this.showRuns(scope);
    } catch(e) { this.setData({ error: e.message, ...(e.status === 401 ? { connected: false, runs: [], active: null, sheet: null } : {}) }); }
  },
  setProvider(e) { this.setData({ provider: Number(e.detail.value) === 1 ? 'demo' : 'bailian' }); },
  setMode(e) {
    this.showRuns([]);
    this.setData({ mode: Number(e.detail.value) === 1 ? 'wiki' : 'rag' });
    this.refresh();
  },
  quick(e) {
    const action = e.currentTarget.dataset.action;
    const prompts = { plan: '根据我的条件，制定下一次训练计划。', trend: '查看近四周我的训练趋势', meal: '帮我搭配一顿训练后的晚餐', video: '帮我找' + ({ fitness: '卧推', badminton: '后场步法', basketball: '投篮' }[this.data.profile.sport] || '运动') + '教学视频' };
    this.send(prompts[action], action);
  },
  submit() { this.send(this.data.text); },
  async send(message, action) {
    if (this.data.busy || !message || !message.trim()) return;
    this.setData({ busy: true, error: '' });
    try {
      const run = await api.call('/chat', { method: 'POST', data: { message: message.trim(), auto_prepare: true, provider: this.data.provider, knowledge_mode: this.data.mode, ...(action ? { action } : {}) } });
      if (!action) this.setData({ text: '' });
      await this.showReply(run);
    } catch(e) { this.setData({ error: e.message + (e.run_id ? '\n运行编号：' + e.run_id : '') }); }
    finally { this.setData({ busy: false }); }
  },
  async showReply(run) {
    // Keep the receipt visible if a later synchronization fails.
    this.showRuns([run, ...(this._scope || []).filter(r => r.run_id !== run.run_id)]);
    if (run.interaction) this.openSelection(run.run_id);
    this.setData({ busy: false });
    if (run.interaction) return;
    if (wx.pageScrollTo) wx.pageScrollTo({selector: '#answer-' + run.run_id, duration: 220});
    await this.refresh();
  },
  openSelection(id) {
    const sheet = this.data.sheet;
    if (sheet && (typeof id !== 'string' || sheet.id === id)) this.setData({ 'sheet.open': true });
  },
  closeSelection() { if (this.data.sheet && !this.data.busy) this.setData({ 'sheet.open': false }); },
  pickNumber(e) {
    if (this.data.busy) return;
    const field = e.currentTarget.dataset.field;
    const value = this.data.sheet.fields[field].range[Number(e.detail.value)];
    this.setData({ sheet: pick.change(this.data.sheet, {field}, String(value)), error: '' });
  },
  expandPick(e) { this.setData({ ['sheet.fields[' + e.currentTarget.dataset.field + '].expanded']: true }); },
  changePick(e) {
    if (this.data.busy) return;
    this.setData({ sheet: pick.change(this.data.sheet, e.currentTarget.dataset,
      e.type === 'input' ? e.detail.value : undefined), error: '' });
  },
  editLog() { this.setData({ editingLog: !this.data.editingLog }); },
  logPick(e) { this.setData({ [e.currentTarget.dataset.field]: String(e.currentTarget.dataset.value) }); },
  changeView(e) {
    if (this.data.busy) return;
    const {view, reset} = e.currentTarget.dataset;
    const sheet = this.data.sheet;
    if (view === 'food') sheet.foodChoices = true;
    this.setData({ sheet: pick.switchView(sheet, view === 'food' ? 'quick' : view, reset === 'yes'), error: '' });
  },
  async submitPicks(e) {
    const sheet = this.data.sheet;
    if (!sheet || this.data.busy || (sheet.remaining && !sheet.direct)) return;
    let values = sheet.type === 'form' ? sheet.values : { choice: e.currentTarget.dataset.choice };
    if (sheet.direct) {
      const field = sheet.fields.find(f => f.key === sheet.direct);
      const chosen = field.options[Number(e.currentTarget.dataset.option)];
      values = { [field.key]: field.type === 'many' ? [chosen] : chosen };
    }
    this.setData({ busy: true, error: '' });
    try {
      const run = await api.call('/chat/' + encodeURIComponent(sheet.id) + '/select',
        { method: 'POST', data: { values, knowledge_mode: this.data.mode, ...(sheet.initial ? {adjust: true} : sheet.view !== 'full' ? {quick: true} : {}) } });
      await this.showReply(run);
    } catch (err) {
      if ([409, 401].includes(err.status)) {
        this.setData({ sheet: null, busy: false });
        await this.refresh();
      }
      this.setData({ error: err.message });
    } finally { this.setData({ busy: false }); }
  },
  async confirmPlan(e) {
    if (this.data.busy) return;
    const plan = this.data.runs.map(r => r.draft_plan).find(p => p && p.id === e.currentTarget.dataset.id);
    if (!plan) return;
    const decision = await wx.showModal({ title: '采用这份计划？', content: plan.title + '，共' + plan.total_minutes + '分钟。' });
    if (!decision.confirm) return;
    this.setData({ busy: true, error: '' });
    let error = '';
    try { await api.call('/plans/' + plan.id + '/confirm', { method: 'POST', data: { expected_version: plan.base_version } }); wx.showToast({ title: '计划已采用' }); }
    catch(e) { error = e.message; }
    finally { this.setData({ busy: false }); await this.refresh(); if (error) this.setData({ error }); }
  },
  async recordDecision(e) {
    if (this.data.busy || !this.data.pendingId) return;
    const decision = e.currentTarget.dataset.decision;
    let data;
    try {
      if (decision === 'confirm') data = { minutes: number(this.data.toolMinutes, '时长', 1, 600, true), difficulty: number(this.data.toolDifficulty, '难度', 1, 10, true), notes: this.data.toolNotes };
    } catch(e) { return this.setData({ error: e.message }); }
    this.setData({ busy: true, error: '' });
    let error = '';
    try { await api.call('/chat/' + this.data.pendingId + '/tool/' + decision, { method: 'POST', ...(data ? { data } : {}) }); }
    catch(e) { error = e.message; }
    finally { this.setData({ busy: false }); await this.refresh(); if (error) this.setData({ error }); }
  },
  openSource(e) {
    const { id, revision } = e.currentTarget.dataset;
    wx.navigateTo({ url: '/pages/material/index?id=' + encodeURIComponent(id) + '&mode=' + this.data.mode + (revision ? '&revision=' + encodeURIComponent(revision) : '') });
  },
  copyLink(e) { const url = e.currentTarget.dataset.url; if (url && /^https?:\/\//.test(url)) wx.setClipboardData({ data: url }); },
  growth() { wx.navigateTo({ url: '/pages/growth/index' }); }
});
