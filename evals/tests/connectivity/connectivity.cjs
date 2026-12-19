const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const source = fs.readFileSync(path.join(__dirname, '../../../src/miniapp-connectivity/pages/index/index.js'), 'utf8');
function setup(environment = 'trial', debugMode = 'success') {
  let page, request, debugCalls = 0, debugOptions;
  const task = { aborted: false, abort() { this.aborted = true; } };
  vm.runInNewContext(source, {
    Page(value) { page = value; }, Date, setTimeout, clearTimeout,
    wx: { getAccountInfoSync: () => ({ miniProgram: { envVersion: environment } }),
      request(value) { request = value; return task; },
      ...(debugMode === 'unsupported' ? {} : { setEnableDebug(value) {
        debugCalls++;
        debugOptions = value;
        if (debugMode === 'success') value.success();
        if (debugMode === 'fail') value.fail({ errMsg: 'setEnableDebug:fail synthetic' });
      } }) }
  });
  page.data = { ...page.data };
  page.setData = (value) => Object.assign(page.data, value);
  page.onLoad();
  return { page, task, get request() { return request; }, get debugCalls() { return debugCalls; }, get debugOptions() { return debugOptions; } };
}
const ok = setup();
assert.equal(ok.debugCalls, 1);
assert.equal(ok.debugOptions.enableDebug, true);
ok.page.testIp();
assert.equal(ok.request.url, 'http://101.201.105.223/api/health');
ok.request.success({ statusCode: 200, data: { status: 'ok' } });
assert.match(ok.page.data.result, /连接成功/);
ok.request.complete();
assert.equal(ok.page.data.busy, false);
const blocked = setup();
blocked.request.complete();
blocked.page.testDomain();
blocked.request.success({ statusCode: 403, data: '<html>blocked</html>' });
assert.match(blocked.page.data.result, /连接未通过/);
assert.doesNotMatch(blocked.page.data.result, /连接成功/);
const failure = setup();
failure.page.testIp();
failure.request.fail({ errMsg: 'request:fail url not in domain list' });
assert.match(failure.page.data.result, /url not in domain list/);
const release = setup('release');
release.page.testIp();
assert.equal(release.request, undefined);
assert.equal(release.debugCalls, 0);
const debugFail = setup('trial', 'fail');
assert.equal(debugFail.request, undefined);
assert.match(debugFail.page.data.debugState, /synthetic/);
const unsupported = setup('trial', 'unsupported');
assert.equal(unsupported.request, undefined);
const waiting = setup('trial', 'pending');
waiting.page.testIp();
assert.equal(waiting.request, undefined);
waiting.debugOptions.success();
assert.equal(waiting.request.url, 'http://101.201.105.223/api/health');
const leaving = setup();
leaving.page.testIp();
leaving.page.onUnload();
assert.equal(leaving.task.aborted, true);
const before = leaving.page.data.result;
leaving.request.fail({ errMsg: 'request:fail abort' });
assert.equal(leaving.page.data.result, before);
console.log('PASS: debug-before-request, debug failure/absence, response validation, release guard and cancellation');
