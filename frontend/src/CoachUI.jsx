import React from 'react';

const strokes = {
  search:'M18 10.5a7.5 7.5 0 1 1-15 0 7.5 7.5 0 1 1 15 0M16 16l5 5',
  chat:'M20 14a5 5 0 0 1-5 5H9l-5 3V9a5 5 0 0 1 5-5h6a5 5 0 0 1 5 5z M9 10h6 M9 14h4',
  records:'M6 5H5a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2V7a2 2 0 0 0-2-2H6 M7 3v4 M17 3v4 M3 10h18 M9 15l2 2 4-4',
  profile:'M16 8a4 4 0 1 1-8 0 4 4 0 1 1 8 0 M4 21v-1a6 6 0 0 1 6-6h4a6 6 0 0 1 6 6v1',
  history:'M3 11a9 9 0 1 1 2 7M3 5v6h6 M12 7v5l3 2',
  switch:'M4 4h16v16H4zM10 4v16M6.5 8h1M6.5 12h1',
  edit:'M14 5l5 5 M4 20l1-5L17 3a2 2 0 0 1 3 0l1 1a2 2 0 0 1 0 3L9 19z',
  tune:'M3 6h4m4 0h10M3 17h10m4 0h4M11 6a2 2 0 1 0-4 0 2 2 0 0 0 4 0M17 17a2 2 0 1 0-4 0 2 2 0 0 0 4 0',
  growth:'M3 3v17h18M6 15l5-6 4 3 6-8',
  meal:'M4 3v6a3 3 0 0 0 6 0V3 M7 3v18 M19 21V3c-3 2-5 6-5 11h5',
  video:'M5 4h14a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2 M10 9l5 3-5 3z',
  copy:'M10 8h9a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2h-9a2 2 0 0 1-2-2v-9a2 2 0 0 1 2-2M4 16H3V5a2 2 0 0 1 2-2h11v1',
  check:'M4 12l5 5L20 6', close:'M6 6l12 12M6 18L18 6', down:'M6 9l6 6 6-6',
  clock:'M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0 M12 7v5l3 2',
  go:'M9 5l7 7-7 7', exit:'M11 4H5v16h6 M9 12h10 M15 8l4 4-4 4',
  badminton:'M13 3l8 8-8 8-8-8z M15 5L8 14m11-5-9 7M5 11l-2 3a5 5 0 0 0 7 7l3-2',
  basketball:'M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0M2 12h20M12 2v20M5 5q7 7 0 14M19 5q-7 7 0 14',
  fitness:'M3 10v4m3-8v12m3-9v6m6-6v6m3-9v12m3-8v4M3 12h18',
  book:'M12 6Q7 3 3 5v14q4-2 9 1 5-3 9-1V5q-4-2-9 1v14',
};
export function Glyph({name}) {
  return <svg className="ui-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d={strokes[name]}/></svg>;
}

export function Badge(){
  return <svg className="track-mark" viewBox="0 0 40 40" aria-hidden="true">
    <rect width="40" height="40" rx="12" fill="#125740"/>
    <g fill="none" strokeWidth="3.1" strokeLinecap="round" transform="skewX(-13) translate(4.5)">
      <path d="M29 10H17a10 10 0 0 0 0 20h6a10 10 0 0 0 10-10" stroke="white"/>
      <path d="M26 16h-9a4 4 0 0 0 0 8h6a4 4 0 0 0 4-4M32 10l-1 6" stroke="#cdf586"/>
    </g>
  </svg>
}

export function CourtLines({sport}){
  return <svg className="court-lines" viewBox="0 0 180 160" fill="none" aria-hidden="true">
    <g stroke="#ccf3ac" strokeWidth="1.4" transform="rotate(31 99 76)">
      {sport==='basketball'?<>
        <circle cx="126" cy="56" r="70"/><circle cx="126" cy="56" r="24"/>
        <path d="M126 -30v181M34 56h184M70 17q58 40 0 80M182 17q-58 40 0 80"/>
      </>:sport==='fitness'?Array.from({length:6},(_,i)=><rect key={i} x={50+i*9} y={-64+i*9} width={156-i*18} height={210-i*18} rx={76-i*9}/>):<>
        <path d="M44-64h140v292H44zM55-64v292M173-64v292M44 2h140M44 47h140M44 54h140M44 99h140M44 168h140M114-64V2M114 99v120"/>
        <path d="M90 109Q63 66 145 14" strokeDasharray="4 5" strokeWidth="2.2"/>
        <circle cx="145" cy="14" r="6" fill="#cff49d"/><circle cx="90" cy="109" r="5" fill="#cff49d"/>
      </>}
    </g>
  </svg>
}

export function Week({sessions,sport,onRecords}){
  const today=new Date(), start=new Date(today);
  start.setHours(0,0,0,0);
  start.setDate(start.getDate()-(today.getDay()+6)%7);
  const days=Array.from('一二三四五六日',(name,index)=>{
    const day=new Date(start);
    day.setDate(day.getDate()+index);
    const logged=(sessions||[]).filter(s=>s.sport===sport&&new Date(s.created_at).toDateString()===day.toDateString());
    return {name, date:day.getDate(),today:day.toDateString()===today.toDateString(),done:logged.length>0,
      minutes:logged.reduce((sum,s)=>sum+Number(s.minutes||0),0)};
  });
  return <section className="panel compact-card week">
    <div className="section-head"><h3>本周训练</h3><button className="quiet-action" onClick={onRecords}>记一练<Glyph name="go"/></button></div>
    <div className="week-days">{days.map(day=><div key={day.name} className={day.today?'today':''} title={'周'+day.name+' · '+day.minutes+' 分钟'}>
      <span>{day.name}</span><b className={day.done?'done':''} aria-label={day.date+'日，'+day.minutes+'分钟'}>{day.done?<Glyph name="check"/>:day.date}</b>
    </div>)}</div>
    <p>已练 <strong>{days.filter(d=>d.done).length}</strong> 天<span>·</span>累计 <strong>{days.reduce((n,d)=>n+d.minutes,0)}</strong> 分钟</p>
  </section>
}

export function CopyReply({value}){
  const [state,setState]=React.useState('');
  React.useEffect(()=>{if(!state)return;const t=setTimeout(()=>setState(''),2400);return()=>clearTimeout(t)},[state]);
  async function copy(){
    try{
      if(navigator.clipboard?.writeText) await navigator.clipboard.writeText(value);
      else {
        const node=document.createElement('textarea');
        node.value=value; node.style.cssText='position:fixed;left:-9999px;top:0';
        document.body.append(node);
        try{node.select();if(!document.execCommand('copy'))throw Error()}finally{node.remove()}
      }
      setState('已复制');
    }catch{setState('请长按或选中文字复制')}
  }
  return <button className="quiet-action copy-reply" onClick={copy} aria-label="复制回答"><Glyph name={state==='已复制'?'check':'copy'}/><span aria-live="polite">{state||'复制'}</span></button>;
}

export function FindMessage({messages,onJump}){
  const [query,setQuery]=React.useState('');
  const [offset,setOffset]=React.useState(0);
  const needle=query.trim().toLowerCase();
  const indices=needle?messages.map((m,i)=>String(m.text||'').toLowerCase().includes(needle)?i:-1).filter(i=>i>=0).reverse():[];
  function next(){
    if(!indices.length)return;
    onJump(indices[offset%indices.length]);
    setOffset((offset+1)%indices.length);
  }
  return <form className="find-message" role="search" onSubmit={e=>{e.preventDefault();next()}}>
    <Glyph name="search"/>
    <input type="search" placeholder="查找对话" aria-label="查找对话" value={query} onChange={e=>{setQuery(e.target.value);setOffset(0)}}/>
    {needle&&<span aria-live="polite">{indices.length} 条</span>}
    {indices.length>0&&<button type="submit" aria-label="跳到匹配消息"><Glyph name="go"/></button>}
  </form>;
}

export function TrainingStrip({sport,profile,records=false}){
  const level={beginner:'入门',intermediate:'进阶',advanced:'熟练'};
  const name={fitness:'健身',basketball:'篮球',badminton:'羽毛球'}[sport];
  return <div className="training-strip">
    <CourtLines sport={sport}/>
    <div><span>{name} · {level[profile.level]}</span><h1>{records?'今天练得怎么样？':profile.name+'的训练档案'}</h1></div>
    <div className="strip-numbers">
      <div><span>每次计划</span><strong>{profile.available_minutes}</strong> 分钟</div>
      <div><span>每周目标</span><strong>{profile.days_per_week}</strong> 天</div>
    </div>
  </div>;
}
