import test from 'node:test';
import assert from 'node:assert/strict';
import {api,submitAuth} from '../../../src/frontend/src/api.js';
import {citationText,sourceDocuments} from '../../../src/frontend/src/citations.js';
import {newSet,duplicateSet} from '../../../src/frontend/src/trainingDefaults.js';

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
