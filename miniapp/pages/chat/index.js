const api = require('../../lib/api');
const { SPORTS, runView, number } = require('../../lib/format');
Page({
  data: { connected: false, runs: [], text: '', busy: false, error: '', profile: {}, active: null,
    sport: '', provider: 'bailian', mode: 'rag', pendingId: '', toolMinutes: '', toolDifficulty: '5', toolNotes: '' },
  onShow() { this.refresh(); },
  onPullDownRefresh() { this.refresh().finally(() => wx.stopPullDownRefresh()); },
  connect() { wx.switchTab({ url: '/pages/profile/index' }); },
  input(e) { this.setData({ [e.currentTarget.dataset.field || 'text']: e.detail.value }); },
  async refresh() {
    if (this.data.busy) return;
    if (this._session !== api.token()) {
      this._session = api.token();
      this.setData({ connected: false, runs: [], active: null, profile: {}, text: '', pendingId: '', toolNotes: '' });
    }
    if (!api.token()) return this.setData({ connected: false, runs: [], active: null });
    try {
      const state = await api.call('/state');
      const runs = (state.runs || []).filter(r => r.sport === state.profile.sport && (r.knowledge_mode || 'rag') === this.data.mode).reverse().map(runView);
      const pending = [...runs].reverse().find(r => r.status === 'waiting_tool');
      this.setData({ connected: true, profile: state.profile, active: state.active_plan, sport: SPORTS[state.profile.sport], runs,
        pendingId: pending ? pending.run_id : '', toolMinutes: pending && pending.tool_action.minutes || '', error: '' });
    } catch(e) { this.setData({ error: e.message, ...(e.status === 401 ? { connected: false, runs: [], active: null } : {}) }); }
  },
  setProvider(e) { this.setData({ provider: Number(e.detail.value) === 1 ? 'demo' : 'bailian' }); },
  setMode(e) { this.setData({ mode: Number(e.detail.value) === 1 ? 'wiki' : 'rag' }); this.refresh(); },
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
      const run = await api.call('/chat', { method: 'POST', data: { message: message.trim(), provider: this.data.provider, knowledge_mode: this.data.mode, ...(action ? { action } : {}) } });
      this.setData({ text: '' });
      this.setData({ busy: false });
      await this.refresh();
      if (run.status === 'waiting_tool') this.setData({ toolMinutes: run.tool_action.minutes || '', toolDifficulty: '5', toolNotes: '' });
    } catch(e) { this.setData({ error: e.message + (e.run_id ? '\n运行编号：' + e.run_id : '') }); }
    finally { this.setData({ busy: false }); }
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
