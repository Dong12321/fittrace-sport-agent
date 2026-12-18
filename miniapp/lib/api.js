const config = require('../config');
const TOKEN = 'courtwise_mobile_token';
const token = () => wx.getStorageSync(TOKEN) || '';
const clearToken = () => {
  wx.removeStorageSync(TOKEN);
  wx.getStorageInfoSync().keys.filter(key => key.startsWith('cw_record_draft_')).forEach(key => wx.removeStorageSync(key));
};
const fail = (message, status, runId) => Object.assign(new Error(message), { status, run_id: runId });
async function ready() {
  const app = getApp();
  await app.ready;
  if (!config.origin.startsWith('https://') && !['develop', 'trial'].includes(app.globalData.environment)) {
    throw fail('当前HTTP配置仅限开发或体验版。正式版需要可用的HTTPS入口。', 0);
  }
}
async function call(path, options = {}) {
  await ready();
  const auth = options.auth !== false;
  const session = auth ? token() : '';
  if (auth && !session) throw fail('请先到“我”登录账号', 401);
  return new Promise((resolve, reject) => wx.request({
    url: config.origin + '/api' + path, method: options.method || 'GET', data: options.data,
    timeout: 120000,
    header: { 'Content-Type': 'application/json', ...(session ? { Authorization: 'Bearer ' + session } : {}) },
    success(res) {
      if (auth && session !== token()) return reject(fail('账号连接已变化，请刷新页面', 401));
      if (res.statusCode < 200 || res.statusCode >= 300) {
        if (auth && res.statusCode === 401) clearToken();
        const detail = res.data && res.data.detail;
        return reject(fail(typeof detail === 'string' ? detail : '请求未成功（' + res.statusCode + '），请检查输入或连接', res.statusCode, res.data && res.data.run_id));
      }
      resolve(res.data);
    },
    fail(error) { reject(fail(error.errMsg || '网络未连接，请检查本机后端和隧道', 0)); }
  }));
}
async function login(username, password) {
  const result = await call('/auth/mobile/login', { method: 'POST', auth: false,
    data: { username: String(username).trim(), password } });
  clearToken();
  wx.setStorageSync(TOKEN, result.token);
  return result.user;
}
async function logout() {
  const session = token();
  try { if (token()) await call('/auth/logout', { method: 'POST' }); }
  finally { if (session === token()) clearToken(); }
}
async function image(url) {
  await ready();
  if (!url || !url.startsWith('/api/equipment-images/')) return '';
  const session = token();
  if (!session) throw fail('请先登录账号', 401);
  return new Promise((resolve, reject) => wx.downloadFile({
    url: config.origin + url, header: { Authorization: 'Bearer ' + session },
    success(res) {
      if (session !== token()) return reject(fail('账号已变化', 401));
      if (res.statusCode === 200) resolve(res.tempFilePath);
      else reject(fail('图片读取失败', res.statusCode));
    }, fail: () => reject(fail('图片暂时无法读取', 0))
  }));
}
async function upload(data, filePath) {
  await ready();
  const session = token();
  if (!session) throw fail('请先登录账号', 401);
  return new Promise((resolve, reject) => wx.uploadFile({
    url: config.origin + '/api/equipment/upload', filePath, name: 'file',
    header: { Authorization: 'Bearer ' + session }, formData: { data: JSON.stringify(data) },
    success(res) {
      if (session !== token()) return reject(fail('账号已变化', 401));
      let body;
      try { body = JSON.parse(res.data); } catch (_) { return reject(fail('上传结果无效', 502)); }
      if (res.statusCode >= 200 && res.statusCode < 300) resolve(body);
      else reject(fail(typeof body.detail === 'string' ? body.detail : '图片上传失败', res.statusCode));
    }, fail: () => reject(fail('上传未完成，请先刷新检查，避免重复保存', 0))
  }));
}
module.exports = { call, login, logout, token, clearToken, image, upload };
