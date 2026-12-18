import React from 'react';

const fieldLabels={height_cm:'身高',weight_kg:'体重',age:'年龄',activity:'日常活动',restrictions:'饮食禁忌与过敏',taste:'口味与用餐偏好',injury_status:'伤病与训练限制',goal:'当前目标',level:'训练水平',equipment:'器材与环境',available_minutes:'每次训练时间',days_per_week:'每周训练天数',has_court:'训练场地',has_partner:'训练搭档',sport:'运动项目',name:'称呼'};
const valueLabels={beginner:'入门',intermediate:'进阶',advanced:'熟练',fitness:'健身',badminton:'羽毛球',basketball:'篮球'};
const units={height_cm:' cm',weight_kg:' kg',age:' 岁',available_minutes:' 分钟',days_per_week:' 天'};
function displayValue(field,value) {
  if(typeof value==='boolean')return value?'有':'无';
  if(Array.isArray(value))return value.join('、');
  return (valueLabels[value]||String(value))+(units[field]||'');
}

export default function PlanWorkflow({workflow,onProfile}) {
  if(!workflow)return null;
  const known=Object.entries(workflow.collected||{}).filter(([,value])=>value!=null&&value!=='');
  const missing=Array.isArray(workflow.missing)?workflow.missing:[];
  const questions=Array.isArray(workflow.questions)?workflow.questions:[];
  const status={waiting_information:'还需补充',ready:'信息已核对',cancelled:'已取消'}[workflow.status]||'信息核对';
  return <section className="chat-tool-card plan-workflow" aria-label="计划需求核对">
    <div className="section-head"><h3>{workflow.kind==='nutrition'?'饮食计划':'训练计划'} · 需求核对</h3><span className="tag">{status}</span></div>
    {known.length>0&&<details open={known.length<=5}>
      <summary>已知条件（{known.length} 项）</summary>
      <dl>{known.map(([field,value])=><div key={field}><dt>{fieldLabels[field]||field}</dt><dd>{displayValue(field,value)}<small>{workflow.sources?.[field]==='profile'?'来自已保存档案':workflow.sources?.[field]==='user_message'?'来自本次对话':'已提供'}</small></dd></div>)}</dl>
    </details>}
    {missing.length>0&&workflow.status==='waiting_information'&&<><p className="workflow-missing">待补充：{missing.map(field=>fieldLabels[field]||field).join('、')}</p>{questions.length>0&&<ol>{questions.map((question,index)=><li key={index}>{question}</li>)}</ol>}<p className="muted small">直接在对话中回答即可；也可以先补充并保存档案，再回复“继续制定计划”。</p></>}
    {workflow.status==='ready'&&<p className="muted small">将按上述条件生成建议。对话里补充的条件仅用于本次计划；需要长期使用时请保存到档案。</p>}
    {onProfile&&<button type="button" className="text-link" onClick={onProfile}>查看或补充训练档案 ↗</button>}
  </section>;
}
