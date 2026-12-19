const api = require('../../lib/api');
const { date } = require('../../lib/format');
Page({
  data: { series: [], labels: [], selected: 0, points: [], summary: '', matches: [], error: '' },
  onShow() { this.load(); },
  async load() {
    if (this._session !== api.token()) {
      this._session = api.token();
      this.setData({ series: [], labels: [], points: [], summary: '', matches: [], error: '' });
      this.draw([]);
    }
    try {
      const growth = await api.call('/growth');
      const series = [{ name: '训练执行评分', metric: 'score', points: growth.execution }, ...growth.strength.map(s => ({ name: s.name + '（kg）', metric: 'weight_kg', points: s.points }))];
      this.setData({ series, labels: series.map(s => s.name), summary: growth.summary, matches: growth.matches.map(p => ({ ...p, dateText: date(p.date) })) });
      this.choose(Math.min(this.data.selected, series.length - 1));
    } catch(e) {
      this.setData({ error: e.message, ...(e.status === 401 ? { series: [], labels: [], points: [], summary: '', matches: [] } : {}) });
      if (e.status === 401) this.draw([]);
    }
  },
  select(e) { this.choose(Number(e.detail.value)); },
  choose(index) {
    const series = this.data.series[index];
    if (!series) return;
    const points = series.points.slice(-30).map(p => ({ ...p, value: p[series.metric], dateText: date(p.date) }));
    this.setData({ selected: index, points }, () => this.draw(points));
  },
  draw(points) {
    const context = wx.createCanvasContext('trend', this);
    const width = 300, height = 180, left = 38, top = 20, bottom = 150;
    context.setFillStyle('#ffffff'); context.fillRect(0, 0, width, height);
    if (!points.length) { context.draw(); return; }
    const values = points.map(p => Number(p.value));
    const min = Math.min(...values), max = Math.max(...values), span = Math.max(1, max - min);
    context.setFillStyle('#68796e'); context.setFontSize(11); context.fillText(String(max), 2, top + 5); context.fillText(String(min), 2, bottom);
    context.setStrokeStyle('#dbe3d6'); context.beginPath(); context.moveTo(left, top); context.lineTo(left, bottom); context.lineTo(width - 10, bottom); context.stroke();
    const positions = values.map((value, i) => ({ x: points.length === 1 ? 160 : left + i * (width - left - 16) / (points.length - 1), y: bottom - (value - min) / span * (bottom - top - 10) }));
    context.setStrokeStyle('#245442'); context.setLineWidth(2); context.beginPath();
    positions.forEach((p, i) => i ? context.lineTo(p.x, p.y) : context.moveTo(p.x, p.y)); context.stroke();
    context.setFillStyle('#245442'); positions.forEach(p => { context.beginPath(); context.arc(p.x, p.y, 3, 0, Math.PI * 2); context.fill(); }); context.draw();
  }
});
