const api = require('../../lib/api');
const { number } = require('../../lib/format');
Page({
  data: { sport: 'fitness', items: [], name: '', brand: '', notes: '', weight: '', reps: '', string: '', tension: '', photo: '', busy: false, error: '', notice: '', uncertain: false,
    kindIndex: 0, kinds: ['achievement', 'other'], kindNames: ['个人成绩', '其他装备'] },
  onShow() { this.load(); },
  field(e) { this.setData({ [e.currentTarget.dataset.field]: e.detail.value }); },
  kind(e) { this.setData({ kindIndex: Number(e.detail.value) }); },
  async load() {
    if (this._session !== api.token()) {
      this._session = api.token();
      this.setData({ items: [], name: '', brand: '', notes: '', weight: '', reps: '', string: '', tension: '', photo: '', error: '', notice: '', uncertain: false });
    }
    try {
      const state = await api.call('/state');
      const sport = state.profile.sport;
      const items = await Promise.all(state.equipment.filter(x => x.sport === sport).map(async x => {
        let photo = '';
        try { photo = await api.image(x.image_url); } catch(_) {}
        return { ...x, photo, imageUnavailable: !!x.image_url && !photo };
      }));
      this.setData({ sport, items, uncertain: false, kinds: sport === 'fitness' ? ['achievement', 'other'] : ['racket', 'shoes', 'string', 'other'],
        kindNames: sport === 'fitness' ? ['个人成绩', '其他装备'] : ['球拍/球类装备', '球鞋', '球线', '其他'], kindIndex: 0 });
    } catch(e) { this.setData({ error: e.message, ...(e.status === 401 ? { items: [], photo: '' } : {}) }); }
  },
  async photo() {
    try {
      const selected = await wx.chooseMedia({ count: 1, mediaType: ['image'], sourceType: ['album', 'camera'] });
      const photo = selected.tempFiles[0];
      if (photo.size > 5 * 1024 * 1024) return this.setData({ error: '图片不能超过5MB' });
      this.setData({ photo: photo.tempFilePath, error: '' });
    } catch(e) { if (!String(e.errMsg || '').includes('cancel')) this.setData({ error: '未能选取图片，请检查微信权限或稍后重试' }); }
  },
  removePhoto() { this.setData({ photo: '' }); },
  async save() {
    if (this.data.busy || this.data.uncertain) return;
    if (!this.data.name.trim()) return this.setData({ error: '请填写名称' });
    let body = { sport: this.data.sport, kind: this.data.kinds[this.data.kindIndex], name: this.data.name.trim(), brand: this.data.brand, notes: this.data.notes, visibility: 'private' };
    try {
      if (this.data.sport === 'fitness') {
        body.weight_kg = this.data.weight === '' ? null : number(this.data.weight, '重量', 0, 1000);
        body.reps = this.data.reps === '' ? null : number(this.data.reps, '次数', 1, 1000, true);
      } else {
        body.string_model = this.data.string;
        body.tension_lbs = this.data.tension === '' ? null : number(this.data.tension, '磅数', 5, 50);
      }
    } catch(e) { return this.setData({ error: e.message }); }
    this.setData({ busy: true, error: '', notice: '' });
    try {
      if (this.data.photo) await api.upload(body, this.data.photo);
      else await api.call('/equipment', { method: 'POST', data: body });
      this.setData({ name: '', brand: '', notes: '', weight: '', reps: '', string: '', tension: '', photo: '', notice: '已保存，网页端也能看到。' });
      await this.load();
    } catch(e) {
      this.setData({ error: e.message + '\n如结果不确定，请先刷新列表确认是否已保存，再添加。', uncertain: !e.status || e.status >= 500 });
    } finally { this.setData({ busy: false }); }
  },
  async remove(e) {
    if (this.data.busy) return;
    const choice = await wx.showModal({ title: '移除这条展示？', content: '对应照片也会删除，网页同步移除。' });
    if (!choice.confirm) return;
    this.setData({ busy: true, error: '' });
    try { await api.call('/equipment/' + e.currentTarget.dataset.id, { method: 'DELETE' }); await this.load(); }
    catch(e) { this.setData({ error: e.message }); }
    finally { this.setData({ busy: false }); }
  }
});
