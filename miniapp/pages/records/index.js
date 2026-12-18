const api = require('../../lib/api');
const { SPORTS, recordView, number } = require('../../lib/format');
const fresh = () => ({ minutes: '30', difficulty: '5', completion: '', pain: 'none', pain_location: '', notes: '', exercises: [], session_type: 'training', wins: '', losses: '', shots_made: '', shots_attempted: '' });
const idempotency = () => 'mini-' + Date.now() + '-' + Math.random().toString(36).slice(2, 12);
Page({
  data: { connected: false, sport: 'fitness', sportName: '健身', form: fresh(), history: [], busy: false, error: '', notice: '', exerciseName: '', uncertain: false },
  onShow() { this.refresh(); },
  onHide() { this.saveDraft(); },
  onUnload() { this.saveDraft(); },
  onPullDownRefresh() { this.refresh().finally(() => wx.stopPullDownRefresh()); },
  connect() { wx.switchTab({ url: '/pages/profile/index' }); },
  saveDraft() {
    if (this._draftKey && this._session === api.token() && api.token()) wx.setStorageSync(this._draftKey, { form: this.data.form, key: this._key, uncertain: this.data.uncertain, payload: this._pendingPayload || null });
  },
  async refresh() {
    if (this.data.busy) return;
    if (this._session !== api.token()) this.setData({ connected: false, history: [], form: fresh(), error: '', notice: '' });
    if (!api.token()) { this._draftKey = ''; return this.setData({ connected: false, history: [], form: fresh() }); }
    try {
      const state = await api.call('/state');
      const draftKey = 'cw_record_draft_' + state.user.id + '_' + state.profile.sport;
      if (draftKey !== this._draftKey || this._session !== api.token()) {
        this._draftKey = draftKey;
        this._session = api.token();
        const saved = wx.getStorageSync(draftKey);
        this._key = saved && saved.key || idempotency();
        this._pendingPayload = saved && saved.payload || null;
        this.setData({ form: saved && saved.form || fresh(), uncertain: !!(saved && saved.uncertain) });
      }
      const history = state.sessions.filter(s => s.sport === state.profile.sport).map(recordView);
      const alreadySaved = this._pendingPayload && history.some(s => s.idempotency_key === this._key);
      if (alreadySaved) {
        this._pendingPayload = null; this._key = idempotency();
        this.setData({ form: fresh(), uncertain: false, notice: '已在服务器找到上次提交的记录，无需重复保存。' });
        this.saveDraft();
      }
      this.setData({ connected: true, sport: state.profile.sport, sportName: SPORTS[state.profile.sport], history });
    } catch(e) { this.setData({ error: e.message, ...(e.status === 401 ? { connected: false, history: [] } : {}) }); }
  },
  field(e) {
    if (this.data.busy || this.data.uncertain) return;
    this.setData({ ['form.' + e.currentTarget.dataset.field]: e.detail.value }); this.saveDraft();
  },
  pain(e) { this.setData({ 'form.pain': ['none', 'discomfort', 'injury'][Number(e.detail.value)] }); this.saveDraft(); },
  type(e) { this.setData({ 'form.session_type': Number(e.detail.value) ? 'match' : 'training' }); this.saveDraft(); },
  exerciseInput(e) { this.setData({ exerciseName: e.detail.value }); },
  addExercise() {
    if (this.data.busy || this.data.uncertain) return;
    const name = this.data.exerciseName.trim();
    if (!name) return this.setData({ error: '先填写动作名称' });
    if (this.data.form.exercises.length >= 30) return this.setData({ error: '一条记录最多30个动作' });
    this.setData({ 'form.exercises': [...this.data.form.exercises, { name, sets: [{ weight_kg: '0', reps: '8', warmup: false }] }], exerciseName: '', error: '' }); this.saveDraft();
  },
  addSet(e) {
    if (this.data.busy || this.data.uncertain) return;
    const exercises = this.data.form.exercises.map((x, i) => i === Number(e.currentTarget.dataset.index) ? { ...x, sets: [...x.sets, { ...(x.sets[x.sets.length - 1] || { weight_kg: '0', reps: '8', warmup: false }) }] } : x);
    if (exercises.some(x => x.sets.length > 100)) return this.setData({ error: '每个动作最多100组' });
    this.setData({ 'form.exercises': exercises }); this.saveDraft();
  },
  setField(e) {
    if (this.data.busy || this.data.uncertain) return;
    const { exercise, set, field } = e.currentTarget.dataset;
    this.setData({ [`form.exercises[${exercise}].sets[${set}].${field}`]: e.detail.value }); this.saveDraft();
  },
  warmup(e) {
    const { exercise, set } = e.currentTarget.dataset;
    this.setData({ [`form.exercises[${exercise}].sets[${set}].warmup`]: e.detail.value }); this.saveDraft();
  },
  removeSet(e) {
    if (this.data.busy || this.data.uncertain) return;
    const { exercise, set } = e.currentTarget.dataset;
    this.setData({ [`form.exercises[${exercise}].sets`]: this.data.form.exercises[exercise].sets.filter((_, i) => i !== Number(set)) }); this.saveDraft();
  },
  removeExercise(e) {
    if (this.data.busy || this.data.uncertain) return;
    this.setData({ 'form.exercises': this.data.form.exercises.filter((_, i) => i !== Number(e.currentTarget.dataset.index)) }); this.saveDraft();
  },
  payload() {
    const f = this.data.form;
    const body = { idempotency_key: this._key, sport: this.data.sport,
      minutes: number(f.minutes, '时长', 1, 600, true), difficulty: number(f.difficulty, '吃力程度', 1, 10, true),
      completion_percent: f.completion === '' ? null : number(f.completion, '完成度', 0, 100, true),
      pain: f.pain, pain_location: f.pain_location, notes: f.notes,
      session_type: this.data.sport === 'fitness' ? 'training' : f.session_type };
    if (this.data.sport === 'fitness') body.exercises = f.exercises.map(x => ({ name: x.name,
      sets: x.sets.map(s => ({ weight_kg: number(s.weight_kg, '重量', 0, 1000), reps: number(s.reps, '次数', 1, 1000, true), warmup: s.warmup })) }));
    if (body.session_type === 'match' && (f.wins !== '' || f.losses !== '')) {
      body.wins = number(f.wins, '胜场', 0, 1000, true); body.losses = number(f.losses, '负场', 0, 1000, true);
    }
    if (this.data.sport === 'basketball' && (f.shots_made !== '' || f.shots_attempted !== '')) {
      body.shots_made = number(f.shots_made, '命中', 0, 100000, true); body.shots_attempted = number(f.shots_attempted, '出手', 0, 100000, true);
      if (body.shots_made > body.shots_attempted) throw new Error('命中数不能大于出手数');
    }
    return body;
  },
  async submit() {
    if (this.data.busy) return;
    let body;
    try { body = this._pendingPayload || this.payload(); }
    catch(e) { return this.setData({ error: e.message }); }
    this._pendingPayload = body;
    this.setData({ busy: true, error: '', notice: '' });
    try {
      await api.call('/sessions', { method: 'POST', data: body });
      this._pendingPayload = null; this._key = idempotency();
      this.setData({ form: fresh(), uncertain: false, notice: '已保存到共同账号，网页刷新后也能看到。' }); this.saveDraft();
    } catch(e) {
      const uncertain = !e.status || e.status >= 500;
      if (!uncertain) { this._pendingPayload = null; this._key = idempotency(); }
      this.setData({ error: e.message, uncertain }); this.saveDraft();
    } finally { this.setData({ busy: false }); await this.refresh(); }
  },
  async reset() {
    if (this.data.busy) return;
    const result = await wx.showModal({ title: '放弃这份本地草稿？', content: '已提交到服务器的记录不会删除；如提交结果不确定，请先刷新核对。' });
    if (!result.confirm) return;
    this._key = idempotency(); this._pendingPayload = null;
    this.setData({ form: fresh(), uncertain: false, error: '', notice: '' }); this.saveDraft();
  }
});
