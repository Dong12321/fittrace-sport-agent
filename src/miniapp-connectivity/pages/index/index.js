const TARGETS = {
  ip: 'http://101.201.105.223/api/health',
  domain: 'https://fittrace.icu/api/health'
};

Page({
  data: { environment: '未确认', debugState: '未开启', debugPending: false, busy: false, target: '', result: '点击按钮检查连接。' },
  onLoad() {
    this._closed = false;
    try {
      this.setData({ environment: wx.getAccountInfoSync().miniProgram.envVersion });
      this.prepareInternalTest();
    } catch (_) {
      this.setData({ result: '无法确认运行环境，暂不发起测试。' });
    }
  },
  onUnload() {
    this._closed = true;
    clearTimeout(this._debugTimer);
    if (this._request) this._request.abort();
  },
  prepareInternalTest() {
    if (!['develop', 'trial'].includes(this.data.environment)) return;
    if (typeof wx.setEnableDebug !== 'function') {
      this.setData({ debugState: '当前微信不支持程序开启调试', result: '请更新微信或使用右上角调试入口；尚未验证免手动操作。' });
      return;
    }
    this.setData({ debugPending: true, debugState: '正在请求开启内部调试' });
    let settled = false;
    const finish = (success, message) => {
      if (settled || this._closed) return;
      settled = true;
      clearTimeout(this._debugTimer);
      this.setData({ debugPending: false, debugState: message });
      if (success) this.runTest('ip');
      else this.setData({ result: '自动开启调试未完成。可查看右上角调试入口，或把当前提示反馈给开发者。' });
    };
    this._debugTimer = setTimeout(() => finish(false, '开启调试等待超时'), 5000);
    try {
      wx.setEnableDebug({
        enableDebug: true,
        success: () => finish(true, '调试接口已返回成功；连接结果以下方为准'),
        fail: (error) => finish(false, error.errMsg || '开启调试失败')
      });
    } catch (_) {
      finish(false, '当前环境无法调用调试接口');
    }
  },
  testIp() { this.runTest('ip'); },
  testDomain() { this.runTest('domain'); },
  runTest(kind) {
    if (this.data.busy || this.data.debugPending || this._closed || !TARGETS[kind]) return;
    if (!['develop', 'trial'].includes(this.data.environment)) {
      this.setData({ result: '此测试包仅用于开发版或体验版，不用于正式发布。' });
      return;
    }
    const start = Date.now();
    this.setData({ busy: true, target: TARGETS[kind], result: '正在连接…' });
    this._request = wx.request({
      url: TARGETS[kind], method: 'GET', timeout: 10000,
      success: (res) => {
        if (this._closed) return;
        const ok = res.statusCode === 200 && res.data && res.data.status === 'ok';
        const detail = ok ? '已收到后端健康响应。' : '未收到预期健康响应；请检查网关、状态码和后端。';
        this.setData({ result: `${ok ? '连接成功' : '连接未通过'}\nHTTP ${res.statusCode}\n耗时 ${Date.now() - start}ms\n${detail}` });
      },
      fail: (error) => {
        if (this._closed) return;
        this.setData({ result: `请求未完成\n${error.errMsg || '未知网络错误'}\n耗时 ${Date.now() - start}ms\n请保留原始错误，区分域名校验、HTTP限制、超时和服务器拦截。` });
      },
      complete: () => {
        this._request = null;
        if (!this._closed) this.setData({ busy: false });
      }
    });
  }
});
