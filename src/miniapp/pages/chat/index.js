const api = require('../../lib/api');
const pick = require('../../lib/selection');
const { SPORTS, runView, number } = require('../../lib/format');
Page({
  data: { connected: false, runs: [], threads: [], threadId: '', threadTitle: '新对话', text: '', busy: false, error: '', profile: {}, active: null,
    sheet: null, adoption: null, scrollTarget: '', pulling: false, changing: false, logTimes: [15, 20, 30, 45, 60], logScores: [1,2,3,4,5,6,7,8,9,10],
    sport: '', provider: 'bailian', mode: 'rag', pendingId: '', toolMinutes: '', toolDifficulty: '', toolNotes: '', editingLog: false },
  onShow() { this.refresh(); },
  onUnload() { clearTimeout(this._transition); },
  onPullDownRefresh() { this.refresh().finally(() => wx.stopPullDownRefresh()); },
  async pullHistory() {
    if (this.data.pulling || this.data.busy) return;
    this.setData({ pulling: true });
    try { await this.refresh(); } finally { this.setData({ pulling: false }); }
  },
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
    for (const item of runs) item.paragraphs = pick.paragraphs(item.answer);
    const head = scope[0];
    const editor = head && head.adjustment && !head.interaction && (!this.data.active || this.data.active.id !== head.draft_plan.id);
    const pending = scope.find(r => r.tool_action && r.tool_action.status === 'pending');
    const record = pending && head === pending && !head.interaction && !editor;
    const controls = editor ? head.adjustment : record ? { type: 'record', title: '确认训练记录' } : head && head.interaction;
    const sheet = pick.makeSheet(controls ? {...head, interaction: controls} : null, this.data.sheet);
    const same = pending && pending.run_id === this.data.pendingId;
    this.setData({ runs, sheet, adoption: null, changing: false, pendingId: pending ? pending.run_id : '',
      ...(same ? {} : { editingLog: false,
      toolMinutes: pending && pending.tool_action.minutes || '',
      toolDifficulty: pending && pending.tool_action.difficulty || '', toolNotes: pending && pending.tool_action.notes || '' }) });
  },
  newChat() { return this.refresh('new'); },
  switchChat(e) {
    const item = this.data.threads[Number(e.detail.value)];
    if (item && item.id !== this.data.threadId) return this.refresh(item.id);
  },
  async refresh(target) {
    if (this.data.busy) return;
    if (this._session !== api.token()) {
      this._session = api.token();
      this.setData({ threadId: '', threads: [], threadTitle: '新对话' });
      this._scope = [];
      this.setData({ connected: false, runs: [], active: null, sheet: null, adoption: null, profile: {}, text: '', pendingId: '', toolNotes: '' });
    }
    if (!api.token()) return this.setData({ connected: false, runs: [], active: null, sheet: null, adoption: null });
    try {
      const mode = this.data.mode;
      const request = this._loading = {};
      const state = await api.call('/state', {data:{thread_id:target || this.data.threadId || 'latest', knowledge_mode:mode}});
      if (mode !== this.data.mode || this.data.busy || this._loading !== request || this._session !== api.token()) return;
      if (!target && this.data.profile.sport && state.profile.sport !== this.data.profile.sport) return this.refresh('latest');
      const threads = state.threads || [];
      const chosen = threads.find(t => t.id === state.thread_id);
      const changed = state.thread_id && state.thread_id !== this.data.threadId;
      this.setData({ threads, threadTitle:chosen ? chosen.title : '新对话', threadId:state.thread_id || '',
        ...(changed ? {text:'',sheet:null,pendingId:'',scrollTarget:''} : {}) });
      const scope = (state.runs || []).filter(r => r.sport === state.profile.sport && (r.knowledge_mode || 'rag') === this.data.mode
        && !(r.continuation_of && r.status === 'failed'));
      this.setData({ connected: true, profile: state.profile, active: state.active_plan, sport: SPORTS[state.profile.sport], error: '' });
      this.showRuns(scope);
    } catch(e) { this.setData({ error: e.message, ...(e.status === 401 ? { connected: false, runs: [], active: null, sheet: null, adoption: null } : {}) }); }
  },
  setProvider(e) { this.setData({ provider: Number(e.detail.value) === 1 ? 'demo' : 'bailian' }); },
  setMode(e) {
    this.showRuns([]);
    this.setData({ mode: Number(e.detail.value) === 1 ? 'wiki' : 'rag', threadId:'', threads:[], text:'' });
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
    this.setData({ busy: true, error: '', adoption: null, ...(this.data.sheet ? { 'sheet.open': false } : {}) });
    try {
      const run = await api.call('/chat', { method: 'POST', data: { message: message.trim(), auto_prepare: true,
        ...(this.data.threadId ? {thread_id:this.data.threadId,reply_to:(this._scope[0] || {}).run_id || ''} : {}), provider: this.data.provider, knowledge_mode: this.data.mode, ...(action ? { action } : {}) } });
      if (!action) this.setData({ text: '' });
      await this.showReply(run);
    } catch(e) { this.setData({ error: e.message + (e.run_id ? '\n运行编号：' + e.run_id : '') }); }
    finally { this.setData({ busy: false }); }
  },
  async showReply(run) {
    // Keep the receipt visible if a later synchronization fails.
    this.showRuns([run, ...(this._scope || []).filter(r => r.run_id !== run.run_id)]);
    const prompt = this.data.sheet && !this.data.sheet.initial;
    if (prompt) this.openSelection(run.run_id);
    this.setData({ busy: false, scrollTarget: 'answer-' + run.run_id });
    if (prompt && !run.thread_id) return;
    await this.refresh();
  },
  openSelection(id) {
    const sheet = this.data.sheet;
    if (sheet && (typeof id !== 'string' || sheet.id === id)) this.setData({ 'sheet.open': true, adoption: null });
  },
  closeSelection() { if (this.data.sheet && !this.data.busy) this.setData({ 'sheet.open': false }); },
  showStep(sheet) {
    clearTimeout(this._transition);
    this.setData({ sheet, changing: true, error: '' });
    this._transition = setTimeout(() => this.setData({ changing: false }), 260);
  },
  previousPick() {
    const sheet = this.data.sheet;
    if (!sheet || this.data.busy || sheet.index === 0) return;
    this.showStep(pick.refreshSheet({...sheet, index: sheet.index - 1}));
  },
  focusMessage() {
    this.closeSelection();
    if (this.data.adoption && !this.data.busy) this.dismissAdoption();
  },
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
    sheet.foodChoices = view === 'food';
    const next = sheet.foodChoices ? pick.refreshSheet(sheet) : pick.switchView(sheet, view, reset === 'yes');
    this.setData({ sheet: next, error: '' });
  },
  async submitPicks(e) {
    const sheet = this.data.sheet;
    if (!sheet || this.data.busy || !sheet.open) return;
    const dataset = e.currentTarget.dataset;
    if (dataset.step != null && Number(dataset.step) !== sheet.index) return;
    let values = { choice: dataset.choice };
    if (sheet.type === 'form') {
      const result = pick.advance(sheet, Number(dataset.option));
      if (sheet.index !== result.sheet.index) return this.showStep(result.sheet);
      this.setData({ sheet: result.sheet, error: '' });
      if (!result.values) return;
      values = result.values;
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
  requestAdoption(e) {
    if (this.data.busy) return;
    const plan = this.data.runs.map(r => r.draft_plan).find(p => p && p.id === e.currentTarget.dataset.id);
    if (!plan || (this.data.active && plan.id === this.data.active.id)) return;
    this.closeSelection();
    this.setData({ adoption: {id: plan.id, title: plan.title, minutes: plan.total_minutes} });
  },
  dismissAdoption() { this.setData({ adoption: null }); },
  async confirmPlan(e) {
    if (this.data.busy) return;
    const plan = this.data.runs.map(r => r.draft_plan).find(p => p && p.id === e.currentTarget.dataset.id);
    if (!plan) return;
    if (this.data.adoption && this.data.adoption.id !== plan.id) return;
    this.setData({ busy: true, error: '', adoption: null });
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
