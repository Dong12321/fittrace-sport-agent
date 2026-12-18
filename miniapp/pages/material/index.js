const api = require('../../lib/api');
Page({
  data: { doc: null, error: '' },
  async onLoad(query) {
    try { this.setData({ doc: await api.call('/knowledge/' + encodeURIComponent(query.id) + '?mode=' + (query.mode === 'wiki' ? 'wiki' : 'rag') + (/^\d+$/.test(query.revision || '') ? '&revision=' + query.revision : '')) }); }
    catch(e) { this.setData({ error: e.message }); }
  },
  copy(e) { const url = e.currentTarget.dataset.url; if (/^https?:\/\//.test(url || '')) wx.setClipboardData({ data: url }); }
});
