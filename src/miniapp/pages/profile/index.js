const api = require('../../lib/api');
const { SPORTS, number } = require('../../lib/format');
Page({
  data: { connected: false, loginUsername: '', password: '', profile: {}, username: '', sportIndex: 0, levelIndex: 0,
    sportNames: Object.values(SPORTS), levelNames: ['入门', '进阶', '熟练'], busy: false, error: '', notice: '', debugMessage: '' },
  onShow() { this.refresh(); },
  onPullDownRefresh() { this.refresh(true).finally(() => wx.stopPullDownRefresh()); },
  async refresh(force = false) {
    await getApp().ready;
    if (this._session !== api.token()) {
      this._session = api.token(); this._dirty = false;
      this.setData({ connected: false, profile: {}, username: '', error: '', notice: '' });
    }
    this.setData({ debugMessage: getApp().globalData.debugMessage });
    if (!api.token()) { this._identity = ''; this._dirty = false; return this.setData({ connected: false, profile: {}, username: '' }); }
    try {
      const state = await api.call('/state');
      const identity = state.user.id + ':' + state.profile.sport;
      const useRemote = force || !this._dirty || identity !== this._identity;
      this._identity = identity;
      if (useRemote) { this._dirty = false; this.setData({ profile: state.profile }); }
      this.setData({ connected: true, username: state.user.username, sportIndex: Object.keys(SPORTS).indexOf(state.profile.sport), levelIndex: ['beginner', 'intermediate', 'advanced'].indexOf(this.data.profile.level) });
    } catch(e) { this.setData({ error: e.message, ...(e.status === 401 ? { connected: false, profile: {}, username: '' } : {}) }); }
  },
  loginInput(e) { this.setData({ [e.currentTarget.dataset.field]: e.detail.value }); },
  async login() {
    if (this.data.busy) return;
    if (!this.data.loginUsername.trim() || !this.data.password) return this.setData({ error: '请填写账号和密码' });
    this.setData({ busy: true, error: '', notice: '' });
    try { await api.login(this.data.loginUsername, this.data.password); this._dirty = false; await this.refresh(true); wx.showToast({ title: '登录成功' }); }
    catch(e) { this.setData({ error: e.message }); }
    finally { this.setData({ busy: false, password: '' }); }
  },
  field(e) { this._dirty = true; this.setData({ ['profile.' + e.currentTarget.dataset.field]: e.detail.value }); },
  toggle(e) { this._dirty = true; this.setData({ ['profile.' + e.currentTarget.dataset.field]: e.detail.value }); },
  level(e) { this._dirty = true; const i = Number(e.detail.value); this.setData({ levelIndex: i, 'profile.level': ['beginner', 'intermediate', 'advanced'][i] }); },
  async sport(e) {
    if (this.data.busy) return;
    if (this._dirty) {
      const choice = await wx.showModal({ title: '切换专项？', content: '当前未保存的档案修改将被放弃。' });
      if (!choice.confirm) return;
    }
    this.setData({ busy: true, error: '' });
    try { await api.call('/profile/sport', { method: 'PUT', data: { sport: Object.keys(SPORTS)[Number(e.detail.value)] } }); await this.refresh(true); }
    catch(e) { this.setData({ error: e.message }); }
    finally { this.setData({ busy: false }); }
  },
  async save() {
    if (this.data.busy) return;
    let profile = { ...this.data.profile };
    try {
      profile.available_minutes = number(profile.available_minutes, '可用分钟', 5, 180, true);
      profile.days_per_week = number(profile.days_per_week, '每周天数', 1, 7, true);
      for (const [key, label, min, max, integer] of [['height_cm', '身高', 100, 250, false], ['weight_kg', '体重', 25, 400, false], ['age', '年龄', 18, 100, true]]) {
        profile[key] = profile[key] === '' || profile[key] == null ? null : number(profile[key], label, min, max, integer);
      }
    } catch(e) { return this.setData({ error: e.message }); }
    this.setData({ busy: true, error: '', notice: '' });
    try { await api.call('/profile', { method: 'PUT', data: profile }); this._dirty = false; await this.refresh(true); this.setData({ notice: '档案已保存，网页刷新后使用相同条件。' }); }
    catch(e) { this.setData({ error: e.message }); }
    finally { this.setData({ busy: false }); }
  },
  showcase() { wx.navigateTo({ url: '/pages/showcase/index' }); },
  growth() { wx.navigateTo({ url: '/pages/growth/index' }); },
  async logout() {
    if (this.data.busy) return;
    const choice = await wx.showModal({ title: '退出当前账号？', content: '只退出此小程序，不会删除网页账号或训练记录。' });
    if (!choice.confirm) return;
    try { await api.logout(); } catch(_) {}
    this._dirty = false; this.setData({ error: '', notice: '' }); await this.refresh(true);
  }
});
