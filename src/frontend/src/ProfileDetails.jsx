import React from 'react';
import {Field} from './App.jsx';
import MobilePairing from './MobilePairing.jsx';

export default function ProfileDetails({profile,onChange}) {
  const update=(name,value)=>onChange(previous=>({...previous,[name]:value}));
  return <><section className="profile-details">
    <h3>身体与饮食条件 <small>选填</small></h3>
    <p className="muted">制定计划前会先核对这些条件；缺少的信息会在对话中询问，不会自动推测。</p>
    <div className="form-grid">
      {[['age','年龄',18,100,1],['height_cm','身高（cm）',100,250,0.1],['weight_kg','体重（kg）',25,400,0.1]].map(([key,label,min,max,step])=><Field key={key} label={label}>
        <input type="number" inputMode="decimal" min={min} max={max} step={step} value={profile[key]??''} placeholder="未填写" onChange={event=>update(key,event.target.value===''?null:Number(event.target.value))}/>
      </Field>)}
      <Field label="日常活动情况"><input maxLength={300} value={profile.activity??''} placeholder="例如：久坐办公，平时每天步行30分钟" onChange={event=>update('activity',event.target.value)}/></Field>
      <Field label="饮食禁忌与食物过敏" wide><input maxLength={500} value={profile.restrictions??''} placeholder="例如：花生过敏、不吃海鲜；没有也可填写“无”" onChange={event=>update('restrictions',event.target.value)}/></Field>
      <Field label="口味与用餐偏好" wide><input maxLength={300} value={profile.taste??''} placeholder="例如：清淡、素食、食堂就餐，每顿预算30元" onChange={event=>update('taste',event.target.value)}/></Field>
      <Field label="伤病与训练限制" wide><textarea rows={2} maxLength={500} value={profile.injury_status??''} placeholder="例如：右膝近期不适，避免跳跃；没有可填写“无”" onChange={event=>update('injury_status',event.target.value)}/></Field>
    </div>
  </section><MobilePairing/></>;
}
