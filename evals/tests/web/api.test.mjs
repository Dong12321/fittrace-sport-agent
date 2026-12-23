import test from 'node:test';
import assert from 'node:assert/strict';
import {api,submitAuth,chatStream} from '../../../src/frontend/src/api.js';

test('SSE preserves split Chinese characters and requires a terminal receipt',async t=>{
  let response;
  const calls=[];
  t.mock.method(globalThis,'fetch',async (url,opts)=>{
    calls.push(url);
    assert.equal(opts.headers.Accept,'text/event-stream');
    const bytes=new TextEncoder().encode(response);
    return new Response(new ReadableStream({start(controller){
      for(const b of bytes)controller.enqueue(Uint8Array.of(b));
      controller.close();
    }}));
  });
  const partial=[];
  response=': ping\r\n\r\nevent: delta\r\ndata: {"text":"恢复"}\r\n\r\nevent: done\r\ndata: {"answer":"恢复训练"}\r\n\r\n';
  assert.deepEqual(await chatStream({},undefined,(type,x)=>partial.push([type,x.text])),{answer:'恢复训练'});
  assert.deepEqual(partial,[['delta','恢复']]);
  response='event: error\ndata: {"detail":"工具失败","status":502}\n\n';
  await assert.rejects(chatStream({},undefined,()=>{}),/工具失败/);
  response='event: progress\ndata: {"label":"等候"}\n\n';
  await assert.rejects(chatStream({},undefined,()=>{}),/提前结束/);
  assert.deepEqual(calls,Array(3).fill('/api/chat/stream'));
});
import {citationText,sourceDocuments} from '../../../src/frontend/src/citations.js';
import {newSet,duplicateSet} from '../../../src/frontend/src/trainingDefaults.js';
import {conversationState} from '../../../src/frontend/src/conversation.js';

test('Restored messages, draft and reply reference share one sport and knowledge mode',()=>{
  const draft={id:'proposed',base_version:0};
  const state={profile:{sport:'fitness'},runs:[
    {sport:'basketball',run_id:'unrelated',draft_plan:{id:'foreign',base_version:0}},
    {sport:'fitness',knowledge_mode:'wiki',run_id:'wiki',answer:'替代模式'},
    {sport:'fitness',run_id:'last',answer:'已查询',pending_rule:'rule'},
    {sport:'fitness',run_id:'rule',rule_proposal:{description:'工作日不超过半小时'}},
    {sport:'fitness',run_id:'first',draft_plan:draft},
  ]};
  const result=conversationState(state,'rag');
  assert.deepEqual(result.messages.filter(m=>m.role==='agent').map(m=>m.runId),['first','rule','last']);
  assert.equal(result.messages[3].rule.description,'工作日不超过半小时');
  assert.equal(result.replyTo,'last');
  assert.equal(result.draft,draft);
  assert.equal(conversationState(state,'wiki').draft,null);
  assert.equal(conversationState(state,'wiki').replyTo,'wiki');
  assert.equal(conversationState({...state,active_plan:{sport:'fitness',version:1}},'rag').draft,null);
  state.runs.unshift({sport:'fitness',run_id:'cancel',intent:'cancel_draft'});
  assert.equal(conversationState(state,'rag').draft,null);
  assert(!conversationState(state,'rag').messages.some(m=>m.rule));
});

test('Training sets inherit only the same exercise and stay independent',()=>{
  const previous={weight_kg:60,reps:10,warmup:true};
  const next=newSet(previous);
  assert.deepEqual(next,previous);
  next.weight_kg=65;
  assert.equal(previous.weight_kg,60);
  assert.deepEqual(newSet(),{weight_kg:0,reps:8,warmup:false});
  assert.deepEqual(newSet({weight_kg:0,reps:12,warmup:false}),{weight_kg:0,reps:12,warmup:false});
  const sets=[previous,{weight_kg:70,reps:8,warmup:false}];
  const copied=duplicateSet(sets,0);
  assert.equal(copied.length,3);
  assert.equal(sets.length,2);
  copied[1].reps=6;
  assert.equal(sets[0].reps,10);
  assert.equal(copied[2].weight_kg,70);
});

test('Upload keeps FormData and lets the browser set the multipart boundary', async () => {
  const original=globalThis.fetch;
  try {
    const data=new FormData();data.append('data','{"name":"球拍"}');
    globalThis.fetch=async (url,options)=>{
      assert.equal(url,'/api/equipment/upload');
      assert.equal(options.body,data);
      assert.equal(options.headers['Content-Type'],undefined);
      assert.equal(options.credentials,'same-origin');
      return {ok:true,json:async()=>({id:'saved'})};
    };
    assert.equal((await api('/equipment/upload',{method:'POST',body:data})).id,'saved');
  } finally {globalThis.fetch=original;}
});


test('A typed confirmation leaves exactly one receipt, while button confirmations keep their original card',()=>{
  const preview = {
    sport:'fitness',run_id:'proposal',answer:'建议的训练。训练已记录，共 25 分钟。',
    proposal_answer:'建议的训练。25 分钟。训练记录尚未保存。',
    tool_action:{status:'executed'}, tasks:[{kind:'plan',status:'draft'},{kind:'record',status:'confirmed'}],
  };
  const typed = {sport:'fitness',run_id:'confirmed',record_reply_to:'proposal',answer:'训练已记录，共 25 分钟。'};
  const input = {profile:{sport:'fitness'},runs:[typed,preview]};
  const replies = conversationState(input,'rag').messages.filter(m=>m.role==='agent');
  assert.equal(replies.filter(m=>m.text.includes('训练已记录')).length,1);
  assert.equal(replies[0].text,preview.proposal_answer);
  assert.equal(replies[0].tool,undefined);
  assert.deepEqual(replies[0].tasks,[{kind:'plan',status:'draft'}]);
  const byButton = conversationState({...input,runs:[preview]},'rag').messages[1];
  assert.equal(byButton.text,preview.answer);
  assert.equal(byButton.tool.status,'executed');
  const cancelled = {...typed,answer:'取消了记录'};
  assert.equal(conversationState({...input,runs:[cancelled,preview]},'rag').messages[1].text,preview.proposal_answer);
});

test('User citations use known document titles and never invent unknown sources',()=>{
  const evidence=[{id:'BA-001::01',parent_id:'BA-001',parent_title:'握拍基础',title:'握拍基础 / 步骤'},{id:'BA-001::02',parent_id:'BA-001',title:'握拍基础 / 错误'}];
  assert.equal(citationText('要点[片段ID: BA-001::01]。步骤[BA-001::02]。',evidence),'要点（参考《握拍基础》）。步骤（参考《握拍基础》）。');
  assert.equal(citationText('要点【BA-001::01，BA-001::02】',evidence),'要点（参考《握拍基础》）');
  assert.equal(citationText('未知来源 [片段ID: BA-999::01]。',evidence),'未知来源 。');
  assert.equal(citationText('见 BA-001::01',evidence),'见 （参考《握拍基础》）');
  assert.equal(sourceDocuments(evidence).length,1);
  assert.equal(citationText('参考《握拍基础》',evidence),'参考《握拍基础》');
});
test('API preserves conflict errors rather than treating them as success', async () => {
  const original = globalThis.fetch;
  try {
    globalThis.fetch = async () => ({ok: false, status: 409, json: async () => ({detail: '计划已更新，请重新生成草稿'})});
    await assert.rejects(api('/plans/p1/confirm', {method: 'POST', body: JSON.stringify({expected_version: 1})}), /计划已更新/);
  } finally {globalThis.fetch = original;}
});
test('API reports non-JSON service failures', async () => {
  const original = globalThis.fetch;
  try {
    globalThis.fetch = async () => ({ok: false, status: 502, json: async () => {throw new Error('not json');}});
    await assert.rejects(api('/state'), /502/);
  } finally {globalThis.fetch = original;}
});

test('Auth sends the invite code only with invite registration', async () => {
  const original=globalThis.fetch;
  const calls=[];
  try {
    globalThis.fetch=async (url,options)=>{
      calls.push([url,JSON.parse(options.body)]);
      return {ok:true,json:async()=>({})};
    };
    const credentials={username:'member',password:'test-password'};
    await submitAuth('register',credentials,'ABC234');
    await submitAuth('login',credentials,'ABC234');
    await submitAuth('register',credentials);
    assert.deepEqual(calls,[
      ['/api/auth/register',{...credentials,invite_code:'ABC234'}],
      ['/api/auth/login',credentials],
      ['/api/auth/register',credentials],
    ]);
  } finally {globalThis.fetch=original;}
});

import {selectionState, togglePick} from '../../../src/frontend/src/selection.js';

test('one sheet on a request, one user bubble after multi-step taps, partial results kept once', () => {
  const state = {profile: {sport: 'fitness'}, runs: []};
  const view = () => conversationState(state, 'rag').messages;
  const add = data => state.runs.unshift({sport: 'fitness', display_message: '原始请求', ...data});
  add({run_id:'initial', message:'原始请求', answer:'你想做什么？', interaction:{type:'choice'}});
  assert.equal(view().at(-1).interaction.type, 'choice');
  const meal = {name:'suggest_training_meal', result:{status:'ok'}};
  add({run_id:'more', continuation_of:'initial', message:'内部动作', answer:'条件？已搭配晚餐', other_answer:'已搭配晚餐',
    tool_results:[meal], tasks:[{kind:'plan',status:'waiting_information'},{kind:'meal',status:'ok'}], interaction:{type:'form'}});
  assert.deepEqual(view().map(m=>m.text), ['原始请求','已搭配晚餐']);
  assert.equal(view().at(-1).interaction.type, 'form');
  add({run_id:'fail', continuation_of:'more', status:'failed', answer:'网络异常'});
  assert.equal(view().at(-1).interaction.type, 'form');
  add({run_id:'last', continuation_of:'more', answer:'已完成', draft_plan:{id:'d',base_version:0}});
  const messages = view();
  assert.deepEqual(messages.map(m=>m.text), ['原始请求','已搭配晚餐','已完成']);
  assert.equal(messages.filter(m=>m.role==='user').length, 1);
  assert.deepEqual(messages[1].tasks, [{kind:'meal',status:'ok'}]);
  assert.deepEqual(messages[1].toolResults, [meal]);
  assert.equal(messages[2].draftId, 'd');
  assert.ok(messages.every(m=>!m.interaction));
  state.runs.length = 1;  // Parent fell outside history window.
  assert.deepEqual(view().map(m=>m.text), ['原始请求','已完成']);
});

test('trend disambiguation retires its preview and keeps unrelated tool results', () => {
  const video = {name:'search_tutorial_videos',result:{status:'preview'}};
  const state = {profile:{sport:'fitness'},runs:[
    {sport:'fitness',run_id:'2',continuation_of:'1',answer:'记录'},
    {sport:'fitness',run_id:'1',message:'视频与趋势',interaction:{type:'trend'},other_answer:'视频',
     tool_results:[{name:'get_training_trend',result:{status:'ambiguous'}},video]},
  ]};
  const {messages} = conversationState(state,'rag');
  assert.deepEqual(messages.map(m=>m.text), ['视频与趋势','视频','记录']);
  assert.deepEqual(messages[1].toolResults,[video]);
});

test('no guessed health, mutually exclusive kit choices, numeric checks and risk shortcut', () => {
  const kit = {key:'equipment',type:'many',exclusive:['徒手','健身房常用器械']};
  const fields = [kit, {key:'injury_status',type:'one'}, {key:'has_partner',type:'one',optional:true},
    {key:'weight_kg',type:'number',min:25,max:400,step:0.1}];
  const state = values => selectionState({fields},values);
  assert.equal(state({}).remaining,3);
  assert.deepEqual(togglePick(kit,['哑铃'],'徒手'),['徒手']);
  assert.deepEqual(togglePick(kit,['徒手'],'哑铃'),['哑铃']);
  assert.deepEqual(togglePick(kit,['哑铃'],'杠铃'),['哑铃','杠铃']);
  assert.deepEqual(togglePick(kit,['杠铃'],'杠铃'),[]);
  assert.equal(state({weight_kg:55.55}).remaining,3);
  const valid = {weight_kg:55.5, equipment:['徒手'],injury_status:'无伤痛'};
  assert.deepEqual(state(valid).payload,valid);
  assert.ok(state(valid).complete);
  assert.deepEqual(state({equipment:['徒手'],injury_status:'有伤痛或医嘱限制'}).payload,{injury_status:'有伤痛或医嘱限制'});
});

test('rule clicks produce one response and an adopted draft cannot still say pending', () => {
  const state = {profile:{sport:'fitness'}, runs:[{sport:'fitness',run_id:'1',message:'设置规则',
    pending_rule:'1',rule_proposal:{description:'工作日半小时'},interaction:{type:'rule'},other_answer:''}]};
  const view=()=>conversationState(state,'rag').messages;
  assert.equal(view()[1].rule,null);
  assert.equal(view()[1].interaction.type,'rule');
  state.runs.unshift({sport:'fitness',run_id:'2',continuation_of:'1',answer:'规则已保存'});
  assert.deepEqual(view().map(m=>m.text),['设置规则','规则已保存']);
  state.active_plan={id:'accepted',status:'active',version:1,sport:'fitness'};
  state.runs.unshift({sport:'fitness',run_id:'3',draft_plan:{id:'accepted',base_version:0},
    answer:'已生成训练草稿，尚未生效。\n搭配了晚餐。',tasks:[{kind:'plan',status:'draft'},{kind:'meal',status:'ok'}]});
  assert.equal(view().at(-1).tasks[0].status,'confirmed');
  assert.equal(view().at(-1).text,'搭配了晚餐。');
});

import {composerPrompt} from '../../../src/frontend/src/conversation.js';
import {promptStep, advancePrompt} from '../../../src/frontend/src/selection.js';

test('the composer only hosts controls from the latest reply, never an adopted draft', () => {
  const reply = {role:'agent', runId:'a', interaction:{type:'trend', options:['跑步']}};
  assert.equal(composerPrompt([reply]).spec.type,'trend');
  assert.equal(composerPrompt([reply,{role:'user',text:'新的请求'}]),null);
  assert.equal(composerPrompt([reply,{role:'agent',runId:'b',text:'已完成'}]),null);
  const draft = {role:'agent', runId:'b', draftId:'plan', adjustment:{initial:{available_minutes:20}}};
  assert.equal(composerPrompt([draft],{id:'plan',status:'draft'}).spec,draft.adjustment);
  assert.equal(composerPrompt([draft],{id:'plan',status:'active'}),null);
  assert.equal(composerPrompt([draft],{id:'another',status:'draft'}),null);
  const tool = {status:'pending',minutes:20};
  assert.equal(composerPrompt([{...reply,tool}]).spec.type,'trend');
  assert.equal(composerPrompt([{role:'agent',runId:'c',tool}]).spec.type,'record');
  assert.equal(composerPrompt([{role:'agent',runId:'c',tool:{status:'executed'}}]),null);
});

test('combined questions advance locally, retain answers and send just the final choices', () => {
  const spec = {type:'form',recommendation:{pending:['injury_status','restrictions'],optional:['age']},fields:[
    {key:'equipment',type:'many'}, {key:'injury_status',type:'one'}, {key:'age',type:'number'},
    {key:'restrictions',type:'many'}]};
  const values = {equipment:['徒手']};
  const one = promptStep(spec,'quick',0,values,false);
  assert.equal(one.direct,'injury_status');
  assert.equal(one.count,2);
  assert.deepEqual(advancePrompt(one,values),{index:0});
  const healthy = {injury_status:'无伤痛'};
  assert.deepEqual(advancePrompt(one,values,healthy),{index:1});
  const two = promptStep(spec,'quick',1,{...values,...healthy},false);
  assert.equal(two.direct,'restrictions');
  assert.equal(promptStep(spec,'quick',1,values,true).direct,'');
  assert.deepEqual(advancePrompt(two,{...values,...healthy},{restrictions:['不吃蛋']}),
    {payload:{...healthy,restrictions:['不吃蛋']}});
  const risk = {injury_status:'有伤痛或医嘱限制'};
  assert.deepEqual(advancePrompt(one,{...values,restrictions:['不吃蛋']},risk),{payload:risk});
  const editor = promptStep(spec,'edit',0,values,false);
  assert.equal(editor.count,1);
  assert.equal(editor.direct,'');
  assert.deepEqual(editor.current.map(f=>f.key),['equipment','injury_status','restrictions']);
});

test('measurement group cannot skip a missing fact and optional metrics stay out of quick picks', () => {
  const fields = ['age','height_cm','weight_kg'].map(key=>({key,type:'number',min:18,max:250,step:key==='age'?1:0.1}));
  const spec={fields:[...fields,{key:'activity',type:'one'}],
    recommendation:{pending:['age','height_cm','weight_kg','activity'], optional:[]}};
  const info={age:32,height_cm:175};
  const step=promptStep(spec,'quick',0,info,false);
  assert.equal(step.current.length,3);
  assert.equal(step.count,2);
  assert.deepEqual(advancePrompt(step,info),{index:0});
  assert.deepEqual(advancePrompt(step,info,{weight_kg:66.5}),{index:1});
  const quick=promptStep({...spec,recommendation:{pending:['activity'],optional:fields.map(f=>f.key)}},'quick',0,info,false);
  assert.deepEqual(advancePrompt(quick,info,{activity:'经常走动'}),{payload:{activity:'经常走动'}});
});

test('a later message retires the prompt and old call to action but preserves other work', () => {
  const state={profile:{sport:'fitness'},runs:[
    {sport:'fitness',run_id:'new',message:'查档案',answer:'当前档案'},
    {sport:'fitness',run_id:'old',message:'训练和晚餐',answer:'点选以继续',other_answer:'晚餐已搭配',
     tasks:[{kind:'meal',status:'ok'},{kind:'plan',status:'waiting_information'}],
     tool_results:[{name:'suggest_training_meal',result:{}}],interaction:{type:'form'}}]};
  const {messages}=conversationState(state,'rag');
  assert.equal(composerPrompt(messages),null);
  assert.deepEqual(messages.map(m=>m.text),['训练和晚餐','晚餐已搭配','查档案','当前档案']);
  assert.deepEqual(messages[1].tasks,[{kind:'meal',status:'ok'}]);
  assert.equal(messages[1].toolResults.length,1);
});

test('a stale cached list cannot project another conversation into the active thread', () => {
  const state = {profile:{sport:'fitness'}, thread_id:'a', runs:[
    {sport:'fitness',thread_id:'b',run_id:'other',message:'别的对话',interaction:{type:'form'}},
    {sport:'fitness',thread_id:'a',run_id:'head',message:'现在的问题',answer:'回答'},
    {sport:'fitness',run_id:'legacy',message:'过去的对话'},
  ]};
  const chat=conversationState(state,'rag');
  assert.equal(chat.messages.length,2);
  assert.equal(chat.replyTo,'head');
  assert.equal(chat.messages[0].text,'现在的问题');
  assert.equal(chat.messages[1].interaction,undefined);
  assert.equal(conversationState({...state,thread_id:'legacy'},'rag').replyTo,'legacy');
});

test('a new safety message retires adoption controls from earlier drafts',()=>{
  const state={profile:{sport:'fitness'},runs:[
    {sport:'fitness', run_id:'s',intent:'safety',answer:'先暂停'},
    {sport:'fitness', run_id:'p', draft_plan:{id:'p1',base_version:0}},
  ]};
  assert.equal(conversationState(state,'rag').draft,null);
});
