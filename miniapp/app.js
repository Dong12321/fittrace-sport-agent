const config = require('./config');
App({
  globalData: { environment: 'unknown', debugMessage: '' },
  onLaunch() {
    try { this.globalData.environment = wx.getAccountInfoSync().miniProgram.envVersion; } catch (_) {}
    this.ready = new Promise((resolve) => {
      if (!config.internalDebug || !['develop', 'trial'].includes(this.globalData.environment)) return resolve();
      this.globalData.debugMessage = '内部体验正在开启调试';
      if (typeof wx.setEnableDebug !== 'function') {
        this.globalData.debugMessage = '请在右上角开启调试后重试'; return resolve();
      }
      let done = false;
      let timer;
      const finish = (message) => {
        if (done) return;
        done = true; clearTimeout(timer); this.globalData.debugMessage = message; resolve();
      };
      timer = setTimeout(() => finish('调试准备超时，可手动开启后刷新'), 5000);
      try { wx.setEnableDebug({ enableDebug: true,
        success: () => finish('内部HTTP体验；请仅使用测试数据'),
        fail: () => finish('请在右上角开启调试后刷新') });
      } catch (_) { finish('请在右上角开启调试后刷新'); }
    });
  }
});
