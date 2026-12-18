// Older internal experience codes used the connectivity probe's entry path.
Page({
  data: { error: '' },
  onLoad() { this.openHome(); },
  openHome() {
    this.setData({ error: '' });
    wx.switchTab({
      url: '/pages/chat/index',
      fail: error => this.setData({ error: error.errMsg || '无法进入首页，请确认已上传并选择最新体验版。' })
    });
  }
});
