const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const root = path.resolve(__dirname, '../../../src/miniapp');
const clone = value => JSON.parse(JSON.stringify(value));
const tick = () => new Promise(resolve => setImmediate(resolve));

function load(relative, globals = {}, overrides = {}) {
  const filename = path.join(root, relative);
  const module = { exports: {} };
  vm.runInNewContext(fs.readFileSync(filename, 'utf8'), { module, exports: module.exports,
    require(name) { return overrides[name] || require(path.resolve(path.dirname(filename), name)); },
    console, setTimeout, clearTimeout, ...globals }, { filename });
  return module.exports;
}

function storage() {
  const values = new Map();
  return { getStorageSync: key => values.get(key), setStorageSync: (key, value) => values.set(key, clone(value)),
    removeStorageSync: key => values.delete(key), getStorageInfoSync: () => ({ keys: [...values.keys()] }) };
}

function page(relative, api, wx = storage()) {
  let result;
  load(relative, { wx, getApp: () => ({ ready: Promise.resolve(), globalData: {} }), Page: value => { result = value; } }, { '../../lib/api': api });
  result.data = clone(result.data);
  result.setData = function(values, callback) {
    for (const [key, value] of Object.entries(values)) {
      const parts = key.replace(/\[(\d+)\]/g, '.$1').split('.');
      let target = this.data;
      for (const part of parts.slice(0, -1)) target = target[part];
      target[parts.at(-1)] = clone(value);
    }
    if (callback) callback();
  };
  return result;
}

const event = (dataset = {}, value = '') => ({ currentTarget: { dataset }, detail: { value } });

test('password login uses web credentials; only device token persists', async () => {
  const wx = storage();
  let pending;
  wx.request = options => { pending = options; };
  const api = load('lib/api.js', { wx, getApp: () => ({ ready: Promise.resolve(), globalData: { environment: 'trial' } }) });
  wx.setStorageSync('courtwise_mobile_token', 'owner-token');
  wx.setStorageSync('cw_record_draft_owner_fitness', { notes: 'private' });
  const request = api.call('/state');
  await tick();
  assert.equal(pending.header.Authorization, 'Bearer owner-token');
  wx.setStorageSync('courtwise_mobile_token', 'new-owner');
  pending.success({ statusCode: 200, data: { private: 'old owner' } });
  await assert.rejects(request, /账号连接已变化/);
  const failed = api.call('/state');
  await tick();
  pending.success({ statusCode: 401, data: { detail: 'expired' } });
  await assert.rejects(failed, /expired/);
  assert.equal(api.token(), '');
  assert.equal(wx.getStorageSync('cw_record_draft_owner_fitness'), undefined);
  const login = api.login(' web-user ', ' test-password-123 ');
  await tick();
  assert.equal(pending.header.Authorization, undefined);
  assert.ok(pending.url.endsWith('/api/auth/mobile/login'));
  assert.equal(pending.data.username, 'web-user');
  assert.equal(pending.data.password, ' test-password-123 ');
  pending.success({ statusCode: 200, data: { token: 'paired-token', user: { id: 'owner' } } });
  await login;
  assert.equal(api.token(), 'paired-token');
  assert.deepEqual(wx.getStorageInfoSync().keys, ['courtwise_mobile_token']);
});

test('login errors remain visible and password clears after either result', async () => {
  let success = false;
  const wx = { showToast() {} };
  const api = { token: () => '', async login(username, password) {
    assert.equal(username, 'web-user'); assert.equal(password, 'test-password-123');
    if (!success) throw new Error('用户名或密码不正确');
  } };
  const p = page('pages/profile/index.js', api, wx);
  p.refresh = async () => {};
  p.data.loginUsername = 'web-user'; p.data.password = 'test-password-123';
  await p.login();
  assert.equal(p.data.error, '用户名或密码不正确');
  assert.equal(p.data.password, ''); assert.equal(p.data.busy, false);
  success = true; p.data.password = 'test-password-123';
  await p.login();
  assert.equal(p.data.password, ''); assert.equal(p.data.error, '');
});

test('HTTP is blocked for release and never silently retried', async () => {
  let calls = 0;
  const wx = { ...storage(), request() { calls++; } };
  wx.setStorageSync('courtwise_mobile_token', 'test');
  const api = load('lib/api.js', { wx, getApp: () => ({ ready: Promise.resolve(), globalData: { environment: 'release' } }) });
  await assert.rejects(api.call('/state'), /正式版需要/);
  assert.equal(calls, 0);
  let app;
  load('app.js', { App: value => { app = value; }, wx: { getAccountInfoSync: () => ({ miniProgram: { envVersion: 'release' } }), setEnableDebug() { calls++; } } });
  app.onLaunch(); await app.ready;
  assert.equal(calls, 0);
});

test('private image download sends auth; stale image cannot enter new account', async () => {
  const wx = storage();
  wx.setStorageSync('courtwise_mobile_token', 'owner');
  let pending;
  wx.downloadFile = options => { pending = options; };
  const api = load('lib/api.js', { wx, getApp: () => ({ globalData: { environment: 'trial' } }) });
  assert.equal(await api.image('https://external.example/image'), '');
  const downloading = api.image('/api/equipment-images/photo-id');
  await tick();
  assert.equal(pending.header.Authorization, 'Bearer owner');
  wx.setStorageSync('courtwise_mobile_token', 'another-owner');
  pending.success({ statusCode: 200, tempFilePath: '/private-photo' });
  await assert.rejects(downloading, /账号已变化/);
});

test('training sets inherit only their own previous set; empty/invalid input is rejected', async () => {
  const state = { user: { id: 'one' }, profile: { sport: 'fitness' }, sessions: [] };
  const api = { token: () => 'token', call: async () => state };
  const p = page('pages/records/index.js', api);
  await p.refresh();
  p.exerciseInput(event({}, '卧推')); p.addExercise();
  p.setField(event({ exercise: 0, set: 0, field: 'weight_kg' }, '60'));
  p.setField(event({ exercise: 0, set: 0, field: 'reps' }, '5'));
  p.addSet(event({ index: 0 }));
  assert.equal(p.data.form.exercises[0].sets[1].weight_kg, '60');
  assert.equal(p.data.form.exercises[0].sets[1].reps, '5');
  p.exerciseInput(event({}, '深蹲')); p.addExercise();
  assert.equal(p.data.form.exercises[1].sets[0].weight_kg, '0');
  p.setField(event({ exercise: 0, set: 0, field: 'weight_kg' }, ''));
  assert.throws(() => p.payload(), /重量/);
  p.setField(event({ exercise: 0, set: 0, field: 'weight_kg' }, '0'));
  p.field(event({ field: 'completion' }, '0'));
  assert.equal(p.payload().completion_percent, 0);
  p.setField(event({ exercise: 0, set: 0, field: 'reps' }, '2.5'));
  assert.throws(() => p.payload(), /整数/);
});

test('lost record response keeps original payload/key and retry saves one record', async () => {
  const state = { user: { id: 'one' }, profile: { sport: 'fitness' }, sessions: [] };
  let attempt = 0;
  const sent = [];
  const api = { token: () => 'token', async call(url, options) {
    if (url === '/state') return state;
    sent.push(clone(options.data));
    if (!attempt++) throw Object.assign(new Error('network lost'), { status: 0 });
    return { id: 'one-record' };
  } };
  const p = page('pages/records/index.js', api);
  await p.refresh(); await p.submit();
  assert.equal(p.data.uncertain, true);
  p.field(event({ field: 'minutes' }, '99'));
  assert.equal(p.data.form.minutes, '30');
  await p.submit();
  assert.deepEqual(sent[0], sent[1]);
  assert.equal(p.data.uncertain, false);
});

test('old tab cannot resurrect another account draft after login', async () => {
  let token = 'first';
  const wx = storage();
  const api = { token: () => token, call: async () => ({ user: { id: 'one' }, profile: { sport: 'fitness' }, sessions: [] }) };
  const p = page('pages/records/index.js', api, wx);
  await p.refresh();
  wx.removeStorageSync(p._draftKey);
  token = 'second';
  p.saveDraft();
  assert.equal(wx.getStorageSync(p._draftKey), undefined);
  await p.refresh();
  p.saveDraft();
  assert.ok(wx.getStorageSync(p._draftKey));
});

test('failed plan confirmation remains visible after successful state refresh', async () => {
  const plan = { id: 'p1', title: '练习', total_minutes: 20, base_version: 0 };
  const api = { token: () => 'token', async call(url) {
    if (url.startsWith('/plans/')) throw new Error('计划已过期');
    return { profile: { sport: 'fitness' }, runs: [], active_plan: null };
  } };
  const p = page('pages/chat/index.js', api, { showModal: async () => ({ confirm: true }) });
  p.data.runs = [{ draft_plan: plan }];
  await p.confirmPlan(event({ id: 'p1' }));
  assert.equal(p.data.error, '计划已过期');
});

test('all registered pages exist, expressions bind dynamically and handlers exist', () => {
  const app = JSON.parse(fs.readFileSync(path.join(root, 'app.json'), 'utf8'));
  assert.equal(app.tabBar.list.length, 3);
  assert.equal(app.pages[0], 'pages/chat/index');
  for (const name of app.pages) {
    const template = fs.readFileSync(path.join(root, name + '.wxml'), 'utf8');
    const p = page(name + '.js', {});
    for (const match of template.matchAll(/wx:(?:if|elif|for)="([^"]*)"/g)) assert.match(match[1], /^\{\{.+\}\}$/);
    for (const match of template.matchAll(/bind(?:tap|input|change)="([^"]+)"/g)) assert.equal(typeof p[match[1]], 'function', name + ': ' + match[1]);
  }
});

test('old experience entry redirects without a backend and preserves navigation failures', () => {
  let navigation;
  const p = page('pages/index/index.js', {}, { switchTab: options => { navigation = options; } });
  p.onLoad();
  assert.equal(navigation.url, '/pages/chat/index');
  navigation.fail({ errMsg: 'switchTab:fail page not found' });
  assert.equal(p.data.error, 'switchTab:fail page not found');
  p.openHome();
  assert.equal(p.data.error, '');
  assert.equal(navigation.url, '/pages/chat/index');
});

test('one chat and one submit, closing a sheet keeps local picks and account change clears them', async () => {
  const run = {sport:'basketball', run_id:'r1', message:'帮我安排运球训练', answer:'缺少条件', other_answer:'',
    interaction:{type:'form', fields:[
      {key:'equipment',type:'many',options:['篮球','徒手'],exclusive:['徒手']},
      {key:'injury_status',type:'one',options:['无伤痛','有伤痛或医嘱限制']},
      {key:'has_partner',type:'one',options:['自己练'],optional:true},
    ], submit:'生成训练计划'}};
  const state = {profile:{sport:'basketball'}, runs:[], active_plan:null};
  let token = 'one';
  const posts = [];
  const api = {token:()=>token, async call(url, options) {
    if (url === '/state') return state;
    posts.push([url,clone(options.data)]);
    if (url === '/chat') {state.runs=[run]; return run;}
    const done = {sport:'basketball', run_id:'r2', continuation_of:'r1', message:'内部动作', display_message:run.message,
      draft_plan:{id:'plan'},answer:'草稿'};
    state.runs = [done, run]; return done;
  }};
  const p = page('pages/chat/index.js',api);
  await p.refresh();
  await p.send(run.message);
  assert.equal(p.data.sheet.open,true);
  assert.equal(p.data.sheet.remaining,2);
  p.changePick(event({field:0,item:1}));
  p.closeSelection();
  await p.refresh();
  assert.equal(p.data.sheet.open,false);
  p.openSelection(event());
  assert.deepEqual(p.data.sheet.values,{equipment:['徒手']});
  p.changePick(event({field:0,item:0}));
  p.changePick(event({field:1,item:0}));
  assert.equal(p.data.sheet.remaining,0);
  await Promise.all([p.submitPicks(event()),p.submitPicks(event())]);
  assert.equal(posts.length,2);
  assert.deepEqual(posts[1],['/chat/r1/select',{knowledge_mode:'rag',values:{equipment:['篮球'],injury_status:'无伤痛'}}]);
  assert.equal(p.data.runs.length,1);
  assert.equal(p.data.runs[0].message,run.message);
  assert.equal(p.data.runs[0].draft_plan.id,'plan');
  assert.equal(p.data.sheet,null);
  state.runs=[run];
  await p.refresh(); p.openSelection(event());
  p.changePick(event({field:0,item:1}));
  token = 'two'; state.runs = [];
  await p.refresh();
  assert.equal(p.data.sheet,null);
  assert.deepEqual(p.data.runs,[]);
});

test('native number picker, exclusive choices and risk exit do not invent information', async () => {
  const run = {sport:'fitness',run_id:'r1',message:'计划', interaction:{type:'form',fields:[
    {key:'age',type:'number',options:[],min:18,max:100,step:1},
    {key:'restrictions',type:'many',options:['无忌口','不吃蛋'],exclusive:['无忌口'],custom:true},
    {key:'injury_status',type:'one',options:['无伤痛','有伤痛或医嘱限制']},
  ]}};
  const api = {token:()=> 'one',call: async()=>({profile:{sport:'fitness'},runs:[run],active_plan:null})};
  const p = page('pages/chat/index.js',api);
  await p.refresh();
  assert.deepEqual(p.data.sheet.values,{});
  p.pickNumber(event({field:0},'10'));
  p.changePick(event({field:1,item:0}));
  p.changePick(event({field:1,item:'other'}));
  p.changePick({...event({field:1},'花生'),type:'input'});
  assert.deepEqual(p.data.sheet.values,{age:28,restrictions:['花生']});
  p.changePick(event({field:2,item:1}));
  assert.deepEqual(p.data.sheet.values,{injury_status:'有伤痛或医嘱限制'});
  assert.equal(p.data.sheet.button,'查看安全提示');
});

test('selection survives a network error and a successful receipt survives a failed refresh', async () => {
  const run = {sport:'fitness',run_id:'a',message:'想练卧推',interaction:{type:'choice',options:['讲解']}};
  let online = true;
  const api = {token:()=> 'test',async call(url) {
    if (!online) throw new Error('网络暂不可用');
    if (url==='/state') return {profile:{sport:'fitness'},runs:[run],active_plan:null};
    online = false;
    return {sport:'fitness',run_id:'b',continuation_of:'a',display_message:run.message,answer:'讲解结果'};
  }};
  const p = page('pages/chat/index.js',api);
  await p.refresh(); p.openSelection(event()); online=false;
  await p.submitPicks(event({choice:'讲解'}));
  assert.ok(p.data.sheet.open);
  assert.match(p.data.error,/网络/);
  online=true;
  await p.submitPicks(event({choice:'讲解'}));
  assert.equal(p.data.sheet,null);
  assert.equal(p.data.runs[0].answer,'讲解结果');
  assert.match(p.data.error,/网络/);
});

test('coach preselects suggestions and sends only a confirmed fact on the quick path', async () => {
  const run = {sport:'fitness',run_id:'first',message:'安排训练',interaction:{type:'form',title:'确认条件',
    recommendation:{model:true,lines:['提升力量'],defaults:{equipment:['徒手'],goal:'提升力量'},
      optional:[],pending:['injury_status']},fields:[
      {key:'goal',type:'one',options:['保持体能','提升力量']},
      {key:'equipment',type:'many',options:['哑铃','徒手'],exclusive:['徒手']},
      {key:'injury_status',type:'one',options:['无伤痛','有伤痛或医嘱限制']},
    ]}};
  const state = {profile:{sport:'fitness'},runs:[],active_plan:null};
  const posts=[];
  const api = {token:()=> 'one',async call(url, options) {
    if (url==='/state') return state;
    posts.push(clone(options.data));
    if (url==='/chat') {state.runs=[run];return run;}
    const done = {sport:'fitness',run_id:'next',continuation_of:'first',display_message:run.message,draft_plan:{id:'p'}};
    state.runs.unshift(done);return done;
  }};
  const p=page('pages/chat/index.js',api);
  await p.refresh(); await p.send(run.message);
  assert.equal(posts[0].auto_prepare,true);
  assert.equal(p.data.sheet.direct,'injury_status');
  assert.equal(p.data.sheet.fields.filter(f=>f.show).length,1);
  p.changeView(event({view:'edit'}));
  assert.deepEqual(p.data.sheet.values,{goal:'提升力量',equipment:['徒手']});
  p.changePick(event({field:1,item:0}));
  assert.deepEqual(p.data.sheet.values.equipment,['哑铃']);
  p.changeView(event({view:'quick',reset:'yes'}));
  await p.submitPicks(event({option:'0'}));
  assert.deepEqual(posts[1],{knowledge_mode:'rag',quick:true,values:{injury_status:'无伤痛'}});
  assert.equal(p.data.runs.length,1);
  assert.equal(p.data.sheet,null);
});

test('combined mini-program card keeps the first answer locally and submits only after the last choice', async () => {
  const run = {sport:'fitness',run_id:'r',message:'训练和饮食',interaction:{
    type:'form',title:'一起安排',recommendation:{defaults:{equipment:['徒手']},pending:['injury_status','restrictions'],optional:[]},
    fields:[{key:'equipment',type:'many',options:['徒手']},
      {key:'injury_status',type:'one',options:['无伤痛','有伤痛或医嘱限制']},
      {key:'restrictions',type:'many',exclusive:['无过敏、无忌口'],options:['无过敏、无忌口','不吃蛋']}]}};
  const posts=[];
  const state={profile:{sport:'fitness'},runs:[run],active_plan:null};
  const p=page('pages/chat/index.js',{token:()=> 'a',async call(url,options) {
    if (url==='/state') return state;
    posts.push([url,clone(options.data)]);
    const done={sport:'fitness',run_id:'result',continuation_of:'r',display_message:'训练和饮食',answer:'已完成'};
    state.runs.unshift(done);
    return done;
  }});
  await p.refresh();p.openSelection(event());
  assert.equal(p.data.sheet.count,2);
  assert.equal(p.data.sheet.direct,'injury_status');
  await p.submitPicks(event({step:0,option:0}));
  await p.submitPicks(event({step:0,option:0})); // stale double tap
  assert.equal(posts.length,0);
  assert.equal(p.data.sheet.direct,'restrictions');
  p.focusMessage();
  assert.equal(p.data.sheet.open,false);
  p.openSelection(event());
  p.previousPick();
  assert.equal(p.data.sheet.index,0);
  assert.equal(p.data.sheet.values.injury_status,'无伤痛');
  await p.submitPicks(event({step:0,option:0}));
  p.changeView(event({view:'food'}));
  assert.equal(p.data.sheet.index,1);
  p.changePick(event({field:2,item:1}));
  await p.submitPicks(event({step:1}));
  assert.deepEqual(posts,[['/chat/r/select',{knowledge_mode:'rag',quick:true,values:{injury_status:'无伤痛',restrictions:['不吃蛋']}}]]);
  assert.equal(p.data.sheet,null);
  assert.equal(p.data.runs.length,1);
});

test('plan adoption is a separate decision above the input and cancellation writes nothing', async () => {
  const plan = {id:'p1',title:'练习',total_minutes:20,base_version:2};
  const calls=[];
  const p=page('pages/chat/index.js',{token:()=> 'a',async call(url,options) {
    if (url==='/state') return {profile:{sport:'fitness'},runs:[],active_plan:plan};
    calls.push([url,clone(options.data)]);
  }},{showToast(){}});
  p.data.runs=[{draft_plan:plan}];
  p.requestAdoption(event({id:'p1'}));
  assert.equal(p.data.adoption.id,'p1');
  p.dismissAdoption();
  assert.equal(p.data.adoption,null);
  assert.equal(calls.length,0);
  p.requestAdoption(event({id:'p1'}));
  await p.confirmPlan(event({id:p.data.adoption.id}));
  assert.deepEqual(calls,[['/plans/p1/confirm',{expected_version:2}]]);
  assert.equal(p.data.adoption,null);
});

test('thread picker scopes messages and preserves structured answer text', async()=>{
  const posts=[];
  const api={token:()=> 'a', async call(url,options){
    if(url==='/state') {
      const id=options.data.thread_id==='latest'?'a':options.data.thread_id;
      return {profile:{sport:'basketball'},active_plan:null,thread_id:id,threads:[{id:'a',title:'投篮'},{id:'b',title:'比赛'}],
        runs:[{run_id:'head-'+id,thread_id:id,sport:'basketball',message:'话题'+id,answer:'## 要点\n\n- **观察**落点'}]};
    }
    posts.push(clone(options.data));
    return {run_id:'r2',thread_id:'b',sport:'basketball',answer:'好的'};
  }};
  const p=page('pages/chat/index.js',api);
  await p.refresh();
  assert.equal(p.data.threadTitle,'投篮');
  assert.equal(p.data.runs[0].paragraphs[0].style,'subtitle-line');
  assert(p.data.runs[0].paragraphs[1].parts.some(s=>s.bold&&s.text==='观察'));
  await p.switchChat({detail:{value:1}});
  assert.equal(p.data.runs[0].message,'话题b');
  await p.send('再说一下');
  assert.equal(posts[0].thread_id,'b');
  assert.equal(posts[0].reply_to,'head-b');
});
