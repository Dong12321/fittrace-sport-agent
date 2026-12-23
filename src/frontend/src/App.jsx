import {FindMessage, TrainingStrip, Badge, Glyph, CourtLines, Week, CopyReply} from './CoachUI.jsx';
import React,{useEffect,useRef,useState} from 'react';
import Threads from './Threads.jsx';
import {AnswerText} from './AnswerText.jsx';
import {api,submitAuth,chatStream} from './api.js';
import {citationText,documentTitle,sourceDocuments} from './citations.js';
import {Records,Growth,Showcase} from './Training.jsx';
import {Admin} from './Admin.jsx';
import {TaskSummary, ReplyTools} from './Conversation.jsx';
import {conversationState, composerPrompt} from './conversation.js';
import PlanWorkflow from './PlanWorkflow.jsx';
import ProfileDetails from './ProfileDetails.jsx';
export const SPORTS={fitness:'健身',badminton:'羽毛球',basketball:'篮球'};
export const list=v=>Array.isArray(v)?v:[];
export const date=v=>v?new Date(v).toLocaleString('zh-CN',{month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit'}):'';
export const post=(url,body,method='POST')=>api(url,{method,body:JSON.stringify(body)});
export function Field({label,children,wide=false}){return <label className={`field ${wide?'wide':''}`}><span>{label}</span>{children}</label>}
export function Button({children,className='',...props}){return <button className={`button ${className}`} {...props}>{children}</button>}
export function Empty({children}){return <div className="empty">{children}</div>}
export function Alert({error}){return error?<div className="alert" role="alert">{error}</div>:null}
export function PageTitle({title,text}) {
  return <div className="page-heading"><div><h1>{title}</h1>{text&&<p>{text}</p>}</div></div>;
}

const ICONS = {
  court: 'M4 5h16v14H4z M12 5v14 M4 10h16 M4 14h16',
  chat: 'M5 5h14v11H9l-4 3z M8 9h8 M8 12h5',
  records: 'M5 4h14v16H5z M9 8h6 M9 12h6 M9 16h4',
  profile: 'M4 6h16v13H4z M8 10h3v4H8z M14 10h3 M14 14h3',
  exit: 'M11 4H5v16h6 M9 12h10 M15 8l4 4-4 4',
  send: 'M12 19V5 M6 11l6-6 6 6',
  arrow: 'M5 12h14 M13 6l6 6-6 6',
};
export function Icon({name}) {
  return <svg className="ui-icon" aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round"><path d={ICONS[name]}/></svg>;
}

const NAV=[['chat','对话'],['records','训练记录'],['profile','训练档案']];
const LEVELS={beginner:'入门',intermediate:'进阶',advanced:'熟练'};
const emptyProfile={name:'运动伙伴',sport:'fitness',level:'beginner',goal:'建立稳定的运动习惯',available_minutes:30,days_per_week:3,has_court:false,has_partner:false,equipment:'',height_cm:null,weight_kg:null,age:null,activity:'',restrictions:'',taste:'',injury_status:''};
export function Brand() {
  return <a className="brand" href="/"><img className="track-mark" src="/assets/fittrace-mark.svg" alt=""/><span>循练</span></a>;
}

function Auth({info,onLogin}){
 const [mode,setMode]=useState(info?.bootstrap_admin?'register':'login'),[form,setForm]=useState({username:'',password:''}),[error,setError]=useState(''),[busy,setBusy]=useState(false);
 const [inviteCode,setInviteCode]=useState('');
 const requiresInvite=mode==='register'&&info?.invite_required;
 async function submit(e){e.preventDefault();setBusy(true);setError('');try{await submitAuth(mode,form,requiresInvite?inviteCode:undefined);await onLogin()}catch(e){setError(e.message)}finally{setBusy(false)}}
 const [visible,setVisible]=useState(false);
 const register=mode==='register';
 return <main className="login-stage">
   <section className="login-sheet">
     <div className="login-cover">
       <Brand/>
       <div><h1>训练手记</h1><p>健身 · 羽毛球 · 篮球</p></div>
     </div>
     <div className="login-entry">
       <h2>{register?'创建账号':'账号登录'}</h2>
       <p>{info?.bootstrap_admin?'首个注册账号将同时获得本机管理权限。':'与微信小程序共用训练计划、对话和记录。'}</p>
       <Alert error={error}/>
       <form onSubmit={submit}>
         <Field label="账号"><input autoComplete="username" required minLength={2} maxLength={40} placeholder="输入用户名" value={form.username} onChange={e=>setForm({...form,username:e.target.value})}/></Field>
         <div className="password-row"><Field label="密码"><input type={visible?'text':'password'} autoComplete={register?'new-password':'current-password'} required minLength={8} maxLength={128} placeholder={register?'至少 8 位':'输入密码'} value={form.password} onChange={e=>setForm({...form,password:e.target.value})}/></Field>
           <button type="button" aria-label={visible?'隐藏密码':'显示密码'} aria-pressed={visible} onClick={()=>setVisible(!visible)}>{visible?'隐藏':'显示'}</button>
         </div>
         {requiresInvite&&<Field label="邀请码"><input required maxLength={64} value={inviteCode} onChange={e=>setInviteCode(e.target.value)}/></Field>}
         <Button className="primary full" disabled={busy}>{busy?'正在连接…':register?'创建账号':'登录'}</Button>
       </form>
       <button className="text-link" disabled={busy} onClick={()=>{setMode(register?'login':'register');setError('');setVisible(false);setForm({...form,password:''})}}>{register?'已有账号？前往登录':'还没有账号？创建账号'}</button>
     </div>
   </section>
 </main>
}
function Plan({plan,onConfirm,busy,onStart}){return <section className="panel compact-card next-plan"><div className="section-head"><h3>下一次训练</h3><span className="tag">{plan?(plan.status==='draft'?'待确认':'已采用'):'暂无计划'}</span></div>{plan?<><h4>{plan.title}</h4>{plan.rationale&&<details className="plan-info"><summary>查看安排依据</summary><p className="muted">{plan.rationale}</p></details>}<div className="plan-blocks">{list(plan.blocks).map((b,i)=><details key={i}><summary><span>{b.name}</span><b>{b.minutes} 分钟</b><Glyph name="down"/></summary><p>{b.instructions}</p></details>)}</div><div className="plan-total"><Glyph name="clock"/>共 {plan.total_minutes} 分钟</div>{plan.status==='draft'&&<Button className="primary full" disabled={busy} onClick={()=>onConfirm(plan)}>采用这份计划</Button>}</>:<><p className="muted">告诉教练这次能练多久、想练什么。</p><button className="quiet-action start-plan" onClick={onStart} disabled={busy}><Glyph name="records"/>开始拟计划</button></>}</section>}
function SourceCards({items,onOpen,teaching=false}){
  const docs=sourceDocuments(items);
  if(!docs.length)return null;
  return <div className={teaching?'source-cards teaching-sources':'source-cards'}>
    <small>{teaching?'教学资料':docs[0].knowledge_mode==='wiki'?'参考资料 · Wiki':'参考资料'}</small>
    {docs.slice(0,3).map(e=><div className="source-card" key={e.parent_id||e.id}>
      <button type="button" onClick={()=>onOpen(e.parent_id||e.id?.split('::')[0],e.knowledge_mode||'rag',e.revision)}>
        <div><small>{list(e.category).join(' / ')}</small><strong>{documentTitle(e)}</strong></div>
      </button>
      {teaching&&<div className="teaching-links">
        <a href={e.source_url} target="_blank" rel="noreferrer">查看原文</a>
        {list(e.media).filter(item=>item.type==='video').map(item=><a key={item.url} href={item.url} target="_blank" rel="noreferrer">{item.title}</a>)}
      </div>}
    </div>)}
  </div>
}
function ChatAnswer({message,onOpen}){
  const teaching=list(message.evidence).length>0 && list(message.evidence).every(item=>item.verified&&item.review_status==='source_checked');
  const sources=<SourceCards items={message.evidence} onOpen={onOpen} teaching={teaching}/>;
  return <><AnswerText text={citationText(message.text,message.evidence)}/>
    {list(message.evidence).length>0&&<details className="reply-reading"><summary><Glyph name="book"/>参考资料 · {Math.min(3,sourceDocuments(message.evidence).length)}<Glyph name="down"/></summary>{sources}</details>}
    <CopyReply value={citationText(message.text,message.evidence)}/></>;
}
function MaterialModal({doc,onClose,onAsk,onOpen}){if(!doc)return null;return <div className="modal-backdrop" onClick={onClose}><section className="modal" role="dialog" aria-modal="true" aria-label="学习资料" onClick={e=>e.stopPropagation()}><div className="section-head"><span className="muted">资料详情</span><button aria-label="关闭资料" className="icon-button" onClick={onClose}>×</button></div><div className="tag-row"><span className="tag">{SPORTS[doc.sport]}</span><span className="tag">{doc.verified&&doc.review_status==="source_checked"?"已对照原文":"尚未经专业审核"}</span></div><h2>{doc.title}</h2><p className="muted">{list(doc.category).join(' / ')}</p>{doc.knowledge_mode==='wiki'&&<section className="wiki-page-meta">
  <p className="muted">Wiki · 第 {doc.revision} 版</p>
  {doc.revisions?.length>1&&<label>查看版本 <select value={doc.revision} onChange={event=>onOpen(doc.id,'wiki',Number(event.target.value))}>{doc.revisions.map(item=><option key={item.revision} value={item.revision}>第 {item.revision} 版 · {date(item.updated_at)}</option>)}</select></label>}
</section>}<div className="article-body">{(doc.body||doc.text||'').split('\n').map((line,i)=>line.startsWith('## ')?<h3 key={i}>{line.slice(3)}</h3>:line.trim()?<p key={i}>{line}</p>:null)}</div>{!!doc.media?.length&&<div className="media-list">{doc.media.map((m,i)=><a key={i} href={m.url} target="_blank" rel="noreferrer">{m.type==='video'?'▶ 视频':'▧ 图文'} · {m.title||'查看讲解'} ↗{m.access_note&&<small>{m.access_note}</small>}</a>)}</div>}{doc.source_url&&<a className="source-link" href={doc.source_url} target="_blank" rel="noreferrer">查看原始来源 ↗</a>}<p className="muted small">{doc.source}</p>{doc.related_pages?.length>0&&<section className="wiki-related"><h3>关联页面</h3>{doc.related_pages.map(page=><button className="text-link" key={page.id} onClick={()=>onOpen(page.id,'wiki')}>{page.title} ↗</button>)}</section>}<Button className="primary" onClick={()=>onAsk(`请结合我的档案，讲解「${doc.title}」中最适合我先学习的内容。`)}>结合我的情况继续聊 ↗</Button></section></div>}
export default function App(){
 const [auth,setAuth]=useState(null),[state,setState]=useState(null),[loading,setLoading]=useState(true),[error,setError]=useState(''),[notice,setNotice]=useState(''),[tab,setTab]=useState('chat'),[sub,setSub]=useState('overview'),[busy,setBusy]=useState(''),[text,setText]=useState(''),[messages,setMessages]=useState([]),[draft,setDraft]=useState(null),[profile,setProfile]=useState(emptyProfile),[doc,setDoc]=useState(null);
 const knowledgeMode='rag', replyTo=useRef('');
 const [drawer,setDrawer]=useState(''), [folded,setFolded]=useState(false);
 const [live,setLive]=useState(null);
 const [openId,setOpenId]=useState('');
 const picking=useRef(false);
 const controller=useRef(null), follow=useRef(true);
 useEffect(()=>()=>controller.current?.abort(),[]);
 useEffect(()=>{
   const box=historyBox.current;
   if(live && follow.current && box)box.scrollTop=box.scrollHeight;
 },[live]);
 const historyBox=useRef(null), jumpTarget=useRef(null);
 const thread=useRef('latest'), inputs=useRef(new Map()), previousHeight=useRef(null);
 function clearThreads(){
   thread.current='latest';inputs.current.clear();replyTo.current='';
   setDraft(null);setOpenId('');setText('');setMessages([]);setState(null);
 }
 useEffect(()=>{
   function close(e){
     if(e.key!=='Escape'||e.isComposing||e.defaultPrevented)return;
     if(drawer)setDrawer('');
     else if(!doc && openId && !busy){
       setOpenId('');
       if(e.target.closest?.('.prompt-dock') && window.matchMedia('(pointer: fine)').matches)
         composerInput.current?.focus({preventScroll:true});
     }
   }
   document.addEventListener('keydown',close);
   return ()=>{document.removeEventListener('keydown',close)};
 },[drawer,doc,openId,busy]);
 const composerInput=useRef(null), planArea=useRef(null);const isAdminPath=location.pathname.startsWith('/admin');
 async function refresh(restore=false, mode=knowledgeMode, target=thread.current){
   const query=new URLSearchParams({thread_id:target,knowledge_mode:mode});
   const next=await api('/state?'+query);
   const userKey='fittrace-chat:'+next.user.id+':'+next.profile.sport+':'+mode;
   if(target==='latest'){
     let saved;
     try{saved=sessionStorage.getItem(userKey)}catch{}
     if(saved && saved!==next.thread_id && next.threads.some(t=>t.id===saved))return refresh(restore,mode,saved);
   }
   thread.current=next.thread_id;
   try{sessionStorage.setItem(userKey,next.thread_id)}catch{}
   setState(next);
   setProfile({...emptyProfile,...next.profile});
   if(restore){
     const chat = conversationState(next, mode);
     setDraft(chat.draft);
     setMessages(chat.messages);
     replyTo.current = chat.replyTo;
   }
   return next;
 }
 async function initialize(){setLoading(true);setError('');try{const a=await api('/auth/me');setAuth(a);clearThreads();if(a.user){await refresh(true)}}catch(e){setError(e.message)}finally{setLoading(false)}}
 useEffect(()=>{initialize()},[]);useEffect(()=>{
   const box=historyBox.current;
   if(!box)return;
   if(previousHeight.current!==null){
     box.scrollTop+=box.scrollHeight-previousHeight.current;
     previousHeight.current=null;
     return;
   }
   const last=box.querySelectorAll('.message.user');
   const node=jumpTarget.current==null ? last[last.length-1] : box.querySelector('[data-msg="'+jumpTarget.current+'"]');
   jumpTarget.current=null;
   if(controller.current || (busy==='chat' && jumpTarget.current==null)){
     if(follow.current)box.scrollTop=box.scrollHeight;
     return;
   }
   if(node) box.scrollTop+=node.getBoundingClientRect().top-box.getBoundingClientRect().top-20;
 },[messages,tab,loading]);useEffect(()=>{if(notice){const id=setTimeout(()=>setNotice(''),5000);return()=>clearTimeout(id)}},[notice]);
 async function action(name,fn){setBusy(name);setError('');try{return await fn()}catch(e){setError(e.message);if(e.status===401){setDrawer('');setAuth({user:null});clearThreads()}return null}finally{setBusy('')}}
 async function resolveTool(runId, decision, values={}) {
   await action('training-tool', async () => {
     await post(`/chat/${encodeURIComponent(runId)}/tool/${decision}`, values);
     await refresh(true);
   });
 }
 function acceptReply(result,mode){
   replyTo.current=result.run_id;
   const runs=[result,...list(state.runs).filter(r=>r.run_id!==result.run_id)];
   const next = conversationState({...state,runs},mode);
   setState(s=>({...s,runs}));
   setMessages(next.messages);
   setDraft(next.draft);
   const nextPrompt= composerPrompt(next.messages, next.draft);
   const typing = document.activeElement === composerInput.current && window.matchMedia('(pointer: coarse)').matches;
   setOpenId(nextPrompt && !nextPrompt.spec.initial && !typing ? nextPrompt.runId : '');
 }
 async function selectConditions(runId,values,quick=false,adjust=false){
   if(busy||picking.current||replyTo.current!==runId)return;
   picking.current=true;
   setBusy('selection');
   setError('');
   try{
     const result=await post('/chat/'+encodeURIComponent(runId)+'/select',{knowledge_mode:knowledgeMode,values,quick,adjust});
     acceptReply(result,knowledgeMode);
     try{await refresh(true)}catch{setError('已收到结果，其他页面稍后刷新。')}
   }catch(e){
     if([401,409].includes(e.status)){
       setOpenId('');
       if(e.status===401)await initialize();
       else {await refresh(true);setError(e.message)}
     }else throw e;
   }finally{picking.current=false;setBusy('')}
 }
 async function send(value, mode=knowledgeMode, quickAction){
   const message=(value||text).trim();
   if(!message||busy||picking.current||controller.current)return;
   if(window.matchMedia('(pointer: coarse)').matches)composerInput.current?.blur();
   const request=new AbortController();
   controller.current=request;
   let partial='', awaitingChoice=false;
   follow.current=true;
   if(!value)setText('');
   setOpenId('');
   setMessages(m=>[...m,{role:'user',text:message}]);
   setLive({label:'正在连接教练',text:''});
   await action('chat',async()=>{
     let result;
     try{
       result=await chatStream({message,thread_id:thread.current,auto_prepare:true,reply_to:replyTo.current,knowledge_mode:mode,action:quickAction},request.signal,(kind,data)=>{
         if(request.signal.aborted)return;
         if(kind==='delta'){
           partial+=data.text;
           const updated=partial;
           setLive(v=>({...v,text:updated,label:'正在回答'}));
         }else if(kind==='progress'){
           setLive(v=>({...v,label:data.label}));
         }
       });
     }catch(e){
       const stopped=request.signal.aborted;
       const note=stopped?'已停止接收，涉及保存时请先刷新核对。':(e.message||'连接中断，请先刷新核对结果。');
       setMessages(m=>[...m,{role:'agent',text:'',note,retry:message}]);
       if(e.status===401)throw e;
       return;
     }finally{
       controller.current=null;
       setLive(null);
     }
     // The operation may already have committed. Keep its receipt even if refreshing fails.
     awaitingChoice=!!result.interaction || result.tool_action?.status==='pending';
     acceptReply(result,mode);
     try {
       await refresh(true,mode);
     } catch(e) {
       setError('已收到这次答复，其他页面暂未刷新。请核对结果再继续。');
     }
   });
   if(!awaitingChoice && window.matchMedia('(pointer: fine)').matches)composerInput.current?.focus({preventScroll:true});
 }
 function openGrowth(){setTab('profile');setSub('growth');window.scrollTo(0,0)}
 async function confirm(plan){await action('confirm',async()=>{await post(`/plans/${plan.id}/confirm`,{expected_version:plan.base_version??plan.version-1});setDraft(null);await refresh(true);setNotice('计划已采用，训练后回来记录实际完成情况。')})}
 async function switchSport(sport){if(sport===state.profile.sport)return;await action('sport',async()=>{await post('/profile/sport',{sport},'PUT');setDraft(null);setOpenId('');setText('');setSub('overview');await refresh(true,knowledgeMode,'latest')})}
 async function openDoc(id, mode=knowledgeMode, revision) {
   const version = revision ? `&revision=${revision}` : '';
   await action('material', async () => setDoc(await api(`/knowledge/${encodeURIComponent(id)}?mode=${mode}${version}`)));
 }
 async function saveProfile(e){e.preventDefault();await action('profile',async()=>{await post('/profile',profile,'PUT');await refresh();setNotice('训练档案已保存。')})}
 if(loading)return <div className="loading-page"><span className="brand-mark">循</span><p>正在打开你的运动空间…</p></div>;
 if(!auth?.user)return <><Alert error={error}/><Auth info={auth} onLogin={initialize}/></>;
 if(isAdminPath)return <Admin user={auth.user} onLogout={async()=>{await post('/auth/logout',{});location.href='/'}}/>;
 const p=state?.profile||profile,sport=p.sport,active=draft||(state?.active_plan?.sport===sport?state.active_plan:null);
 const pending = composerPrompt(messages, active);
 const showPrompt = pending && (openId === pending.runId || !pending.spec.initial);
 function hasBody(m) {
   if (!m.interaction && !(m.runId && pending?.runId===m.runId && pending.spec.type==='record')) return true;
   return m.interaction?.type==='form' || m.text || m.evidence?.length || m.draftId || m.tasks?.length>1 ||
     m.tool?.detail_summary || (m.tool && pending?.spec.type!=='record') ||
     m.toolResults?.some(t=>['suggest_training_meal','search_tutorial_videos'].includes(t.name) ||
       (t.name==='get_training_trend' && t.result?.status==='ok'));
 }
 function preset(question){
   setText(current=>current.trim()&&!current.includes(question)
     ? (question+' '+current).length<=4000 ? question+' '+current : current
     : current.trim()?current:question);
   composerInput.current?.focus();
 }
 const videoTopic={fitness:'卧推',badminton:'后场步法',basketball:'投篮'}[sport];
 const prompts=sport==='fitness'?['教我认识卧推的动作要领','热量缺口是什么意思？','根据最近反馈复盘训练']:sport==='badminton'?['后场步法应该怎么学？','球拍和球线应该了解什么？','根据最近反馈复盘训练']:['投篮练习应该怎样记录？','讲解基础控球要领','根据最近反馈复盘训练'];
 function navigate(id){
   setDrawer(''); setTab(id); setSub('overview'); setError('');
   window.scrollTo(0,0);
 }
 function jumpTo(i){
   setDrawer('');
   if(tab!=='chat'){jumpTarget.current=i;setTab('chat');return}
   const box=historyBox.current, node=box?.querySelector('[data-msg="'+i+'"]');
   if(node){
     box.scrollTo({top:box.scrollTop+node.getBoundingClientRect().top-box.getBoundingClientRect().top-20,behavior:'smooth'});
     if(!window.matchMedia('(prefers-reduced-motion: reduce)').matches)node.animate([{backgroundColor:'#e2f2e6'},{backgroundColor:'transparent'}],{duration:1100});
   }
 }
 const title=state?.threads?.find(t=>t.id===state.thread_id)?.title;
 async function openThread(id){
   if(busy || controller.current || picking.current)return;
   if(id===thread.current){navigate('chat');return}
   await action('thread',async()=>{
     if(text)inputs.current.set(thread.current,text);
     else inputs.current.delete(thread.current);
     const next=await refresh(true,knowledgeMode,id);
     setOpenId('');setText(inputs.current.get(next.thread_id)||'');
     jumpTarget.current=null;follow.current=true;
     navigate('chat');
     if(window.matchMedia('(pointer: fine)').matches)
       requestAnimationFrame(()=>composerInput.current?.focus({preventScroll:true}));
   });
 }
 async function renameThread(id,title){
   return action('rename',async()=>{
     const updated=await post('/threads/'+id,{title,knowledge_mode:knowledgeMode},'PATCH');
     setState(s=>({...s,threads:s.threads.map(t=>t.id===id?{...t,title:updated.title}:t)}));
     return true;
   });
 }
 async function loadMore(){
   if(busy||!state?.has_older)return;
   await action('older',async()=>{
     const before=state.runs.at(-1).run_id;
     const page=await api('/threads/'+thread.current+'/messages?'+new URLSearchParams({before,knowledge_mode:knowledgeMode}));
     const next={...state,runs:[...state.runs,...page.runs],has_older:page.has_older};
     const chat=conversationState(next,knowledgeMode);
     previousHeight.current=historyBox.current?.scrollHeight??null;
     setState(next);setDraft(chat.draft);setMessages(chat.messages);
   });
 }
 const links=NAV.map(([id,label])=><button type="button" key={id} aria-current={tab===id?'page':undefined} className={tab===id?'active':''} aria-label={label} onClick={()=>navigate(id)}><Glyph name={id}/><strong>{label}</strong></button>);
 return <div className={'app-shell studio '+(folded?'slim ':'')+(drawer?'show-'+drawer:'')}>
   {drawer&&<button className="scrim" aria-label="收起侧栏" onClick={()=>setDrawer('')}/>}
   <aside className="sidebar">
     <div className="identity"><Brand/>
       <button className="rail-close" onClick={()=>setDrawer('')} aria-label="收起菜单"><Glyph name="close"/></button></div>
     <nav aria-label="训练功能">{links}</nav>
     <Threads key={auth.user.id+sport} items={list(state?.threads)} current={state?.thread_id}
       busy={!!busy} open={openThread} rename={renameThread}/>
     <div className="sidebar-bottom">
       {auth.user.role==='admin'&&<a className="admin-entry" href="/admin"><Glyph name="tune"/>管理工作台</a>}
       <div className="account"><span className="avatar">{(p.name||auth.user.username).slice(0,1)}</span>
       <div><strong>{p.name||auth.user.username}</strong><small>{auth.user.username}</small></div><button className="icon-button" aria-label="退出登录" onClick={()=>action('logout',async()=>{await post('/auth/logout',{});setDrawer('');setAuth({user:null});clearThreads()})}><Icon name="exit"/></button></div>
     </div>
   </aside>
   <nav className="mobile-tabs" aria-label="手机导航">{links}</nav>
   <main className={tab==='chat'?'coaching':''}>
     <header className="topbar">
       <div className="top-title">
         <button aria-label="切换导航栏" className="rail-toggle" onClick={()=>window.matchMedia('(max-width: 960px)').matches?setDrawer('nav'):setFolded(v=>!v)}><Glyph name="switch"/></button>
         <strong title={tab==='chat'?title:undefined}>{tab==='chat'?(title||'新对话'):NAV.find(n=>n[0]===tab)?.[1]}</strong>
       </div>
       <div className="sport-controls">
         <div className="sport-tabs" role="group" aria-label="当前项目">{Object.entries(SPORTS).map(([v,l])=><button disabled={!!busy} aria-pressed={sport===v} key={v} onClick={()=>switchSport(v)}><Glyph name={v}/>{l}</button>)}</div>
         <label className="sport-switch"><select aria-label="切换运动项目" value={sport} disabled={!!busy} onChange={e=>switchSport(e.target.value)}>{Object.entries(SPORTS).map(([v,l])=><option value={v} key={v}>{l}</option>)}</select></label>
         {tab==='chat'&&<button className="mobile-new" disabled={!!busy} aria-label="新建对话" onClick={()=>openThread('new')}><Glyph name="edit"/></button>}
         {tab==='chat'&&<button aria-label="查看训练概览" className="open-context" onClick={()=>setDrawer('context')}><Glyph name="records"/></button>}
       </div>
     </header><div className={`page ${tab==='chat'?'chat-page':''}`}><Alert error={error}/>{notice&&<div className="notice" role="status">✓ {notice}</div>}
 {tab==='chat'&&<><div className="conversation-layout"><section className="panel conversation"><div className="conversation-head">{messages.length?<FindMessage key={state?.thread_id} messages={messages} onJump={jumpTo}/>:<h1><Badge/>循练教练</h1>}</div><div ref={historyBox} onScroll={e=>{const b=e.currentTarget;follow.current=b.scrollHeight-b.clientHeight-b.scrollTop<72}} className={messages.length?"chat-history":"chat-history first-chat"} aria-live="polite">
 {state?.has_older && <button className="older" disabled={!!busy} onClick={loadMore}>查看更早消息</button>}
 {!messages.length&&<div className="welcome chat-welcome">
  <div className="chat-cover"><h2>今天想聊什么？</h2><p>{SPORTS[sport]} · {LEVELS[p.level]}</p></div>
  <div className="prompts">{prompts.map(question=><button disabled={!!busy} key={question} onClick={()=>send(question)}>{question}</button>)}</div>
</div>}{messages.map((m,i)=>hasBody(m)&&<article data-msg={i} className={`message ${m.role}`} key={m.runId || state?.thread_id + i}><div>{m.role==='agent'&&<div className="author"><Badge/>循练教练</div>}{m.note?<>{m.text&&<AnswerText text={m.text}/>}<div className="stream-note">{m.note}<button className="text-link" disabled={!!busy} onClick={()=>preset(m.retry)}>放回输入框</button></div></>:m.role==='agent'?<>
      <TaskSummary tasks={m.interaction ? m.tasks?.filter(t=>t.status!=='waiting_information') : m.tasks}/>
      {!(m.draftId && m.draftId===active?.id) && (m.text || m.evidence?.length>0)&&<ChatAnswer message={m} onOpen={openDoc}/>}
      <ReplyTools message={m} draft={active} confirm={confirm} send={send} busy={!!busy}
        resolveTool={resolveTool} openGrowth={openGrowth} openId={openId} setOpenId={setOpenId}
        dockedRecord={pending?.runId === m.runId && pending?.spec.type === 'record'}/>
      {m.draftId && m.draftId===active?.id && (m.text || m.evidence?.length>0) && <details className="draft-extra" open={m.tasks?.length>1}><summary>教练说明与参考资料</summary><ChatAnswer message={m} onOpen={openDoc}/></details>}
    </>:<p>{m.text}</p>}</div></article>)}{live&&<article className="message agent live-answer">
  <div><div className="author"><Badge/>循练教练</div>
    <div className="stream-note" role="status"><span className="spinner"/>{live.label}</div>
    {live.text&&<AnswerText text={live.text}/>}
  </div>
</article>}</div><div className={'write-area' + (showPrompt ? ' has-prompt' : '')}>
  {pending && <PlanWorkflow key={pending.runId + ':' + pending.spec.type} {...pending}
    open={openId===pending.runId} setOpenId={setOpenId} busy={busy} onSelect={selectConditions} resolveTool={resolveTool}/>}
  {!showPrompt && <div className="chat-shortcuts" role="group" aria-label="快捷入口">
  <button type="button" disabled={!!busy} onClick={()=>send('根据我的训练条件，帮我拟一份下一次训练计划。',knowledgeMode,'plan')}><Glyph name="records"/>拟训练计划</button>
  <button type="button" onClick={openGrowth}><Glyph name="growth"/>看训练趋势</button>
  <button type="button" disabled={!!busy} onClick={()=>send('帮我搭配一顿训练后的晚餐',knowledgeMode,'meal')}><Glyph name="meal"/>饮食搭配</button>
  <button type="button" disabled={!!busy} onClick={()=>send('帮我找'+videoTopic+'的教学视频',knowledgeMode,'video')}><Glyph name="video"/>找教学视频</button>
</div>}<form className="composer" onSubmit={e=>{e.preventDefault();send()}}><textarea ref={composerInput} value={text} onFocus={()=>{
   if(window.matchMedia('(pointer: coarse)').matches && busy!=='selection' && busy!=='training-tool')setOpenId('');
 }} onChange={e=>setText(e.target.value)} aria-label="给循练发消息" placeholder="问动作、聊计划，或分享训练感受…" rows={2} maxLength={4000} onKeyDown={e=>{if(e.key==='Enter'&&!e.shiftKey&&!e.nativeEvent.isComposing){e.preventDefault();send()}}}/><div><small className="composer-shortcuts"><kbd>Enter</kbd> 发送 <span><kbd>Shift</kbd> + <kbd>Enter</kbd> 换行</span></small>{live?<button type="button" aria-label="停止生成" title="停止生成" className="stop-stream" onClick={()=>controller.current?.abort()}><span/>停止生成</button>:<button aria-label="发送消息" disabled={!text.trim()||!!busy}><Icon name="send"/></button>}</div></form><p className="chat-disclaimer">训练建议仅供参考，请结合自身状态调整。</p></div></section>
 <aside className="context-column">
   <div className="context-top"><strong>训练概览</strong><button className="rail-close" aria-label="收起训练概览" onClick={()=>setDrawer('')}><Glyph name="close"/></button></div><section className="panel compact-card profile-summary"><CourtLines sport={sport}/><div className="section-head"><h3>{SPORTS[sport]}档案</h3><button className="text-link" aria-label="编辑档案" onClick={()=>navigate('profile')}><Glyph name="edit"/></button></div><strong>{p.goal}</strong><div className="mini-stats"><span><b>{p.available_minutes}</b> 分钟 / 次</span><span><b>{p.days_per_week}</b> 天 / 周</span></div><div className="tag-row"><span className="tag">{LEVELS[p.level]}</span><span className="tag">{p.has_court?'有训练场地':'暂无专项场地'}</span></div></section><div ref={planArea}><Plan plan={active} onConfirm={confirm} busy={!!busy} onStart={()=>{setDrawer('');send('根据我的训练条件，帮我拟一份下一次训练计划。',knowledgeMode,'plan')}}/></div>
 <Week sessions={state?.sessions} sport={sport} onRecords={()=>navigate('records')}/></aside></div></>}
 {tab==='records'&&<Records key={sport} state={state} sport={sport} busy={busy} action={action} refresh={refresh} setNotice={setNotice} onReview={()=>{setTab('chat');send('请根据我刚记录的训练反馈复盘，并说明下一次应该调整什么。')}} onGrowth={openGrowth}/>}
 {tab==='profile'&&<><TrainingStrip sport={sport} profile={p}/><div className="subnav"><button className={sub==='overview'?'active':''} onClick={()=>setSub('overview')}>训练条件</button><button className={sub==='showcase'?'active':''} onClick={()=>setSub('showcase')}>{sport==='fitness'?'力量档案':'我的装备'}</button><button className={sub==='growth'?'active':''} onClick={()=>setSub('growth')}>成长趋势</button></div>{sub==='overview'&&<form className="panel profile-form" onSubmit={saveProfile}><div className="form-grid"><Field label="怎么称呼你"><input required maxLength={40} value={profile.name} onChange={e=>setProfile({...profile,name:e.target.value})}/></Field><Field label="自评水平"><select value={profile.level} onChange={e=>setProfile({...profile,level:e.target.value})}>{Object.entries(LEVELS).map(([v,l])=><option value={v} key={v}>{l}</option>)}</select></Field><Field label="每次可用时间（分钟）"><input required type="number" min="5" max="180" value={profile.available_minutes} onChange={e=>setProfile({...profile,available_minutes:+e.target.value})}/></Field><Field label="每周训练天数"><input required type="number" min="1" max="7" value={profile.days_per_week} onChange={e=>setProfile({...profile,days_per_week:+e.target.value})}/></Field><Field label="你现在最想改善什么？" wide><textarea required rows={3} maxLength={500} value={profile.goal} onChange={e=>setProfile({...profile,goal:e.target.value})}/></Field><Field label="可用器材与训练环境" wide><input maxLength={300} value={profile.equipment} onChange={e=>setProfile({...profile,equipment:e.target.value})} placeholder={sport==='fitness'?'例如：健身房、哑铃、卧推凳':'例如：球拍、球鞋、球场'}/></Field></div><ProfileDetails profile={profile} onChange={setProfile}/><div className="checkbox-row"><label><input type="checkbox" checked={profile.has_court} onChange={e=>setProfile({...profile,has_court:e.target.checked})}/>有可用训练场地</label><label><input type="checkbox" checked={profile.has_partner} onChange={e=>setProfile({...profile,has_partner:e.target.checked})}/>有训练搭档</label></div><div className="form-footer"><p className="muted">{SPORTS[sport]}的条件单独保存，切换项目后使用对应档案。</p><Button className="primary" disabled={!!busy}>保存训练档案</Button></div></form>}{sub==='showcase'&&<Showcase key={sport} sport={sport} action={action} busy={busy} setNotice={setNotice}/ >}{sub==='growth'&&<Growth key={sport} sport={sport}/>}</>}
 </div></main><MaterialModal doc={doc} onOpen={openDoc} onClose={()=>setDoc(null)} onAsk={q=>{setDoc(null);setTab('chat');send(q)}}/></div>
}
