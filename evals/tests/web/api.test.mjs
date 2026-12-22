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
