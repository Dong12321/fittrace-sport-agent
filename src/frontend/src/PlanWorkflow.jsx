import React, {useEffect, useId, useRef, useState} from 'react';
import {advancePrompt, promptStep, togglePick} from './selection.js';
import {Glyph} from './CoachUI.jsx';
import {TrainingTool} from './TrainingTool.jsx';

function PickField({field, value, update, labelled}) {
  const [expanded, setExpanded] = useState(false);
  const [editing, setEditing] = useState(false);
  const {key, label, type, options, optional} = field;
  const many = type === 'many', numeric = type === 'number';
  const visible = options.length > 7 && !expanded
    ? options.filter((v, i) => i < 6 || (many && value?.includes(v))) : options;
  const other = many ? (value || []).find(v => !options.includes(v)) : value;
  const isCustom = editing || (other != null && !options.includes(other) && !numeric);
  const customValue = isCustom ? other || '' : '';
  function changeOther(text) {
    if (!many) return update(text);
    const selected = (value || []).filter(v => options.includes(v) && !field.exclusive.includes(v));
    update(text ? [...selected, text] : selected);
  }
  return <fieldset className={numeric ? 'pick-field numeric' : 'pick-field'}>
    <legend className={labelled ? 'visually-quiet' : ''}>{label}{optional && <small>选填</small>}</legend>
    {numeric && <div className="pick-number">
      <input aria-label={label} type="number" inputMode={field.step === 1 ? 'numeric' : 'decimal'}
        placeholder={options.length ? field.min + '–' + field.max : '选择'} min={field.min} max={field.max} step={field.step}
        value={value ?? ''} onChange={e => update(e.target.value === '' ? '' : Number(e.target.value))}/>
      <span className="pick-unit">{field.unit} <span aria-hidden="true">⌄</span>
        <select aria-label={'选择' + label} value={Number.isInteger(value) ? value : ''}
          onChange={e => update(e.target.value === '' ? '' : Number(e.target.value))}>
          <option value="">请选择{label}</option>
          {Array.from({length: field.max - field.min + 1}, (_, i) => field.min + i).map(n =>
            <option key={n} value={n}>{n} {field.unit}</option>)}
        </select>
      </span>
    </div>}
    {!!options.length && <div className="pick-grid">
      {visible.map(item => {
        const checked = many ? (value || []).includes(item) : value === item;
        return <button type="button" key={item} aria-pressed={checked} className="pick"
          onClick={() => {
            if (!many || field.exclusive.includes(item)) setEditing(false);
            update(togglePick(field, value, item));
          }}>{item}{numeric ? field.unit : ''}</button>;
      })}
      {visible.length < options.length && <button type="button" className="pick more" onClick={() => setExpanded(true)}>更多器械 ＋</button>}
      {field.custom && <button type="button" className="pick" aria-pressed={isCustom}
        onClick={() => {setEditing(!isCustom); changeOther('');}}>其他</button>}
    </div>}
    {isCustom && field.custom && <input autoFocus className="pick-custom" aria-label={'其他' + label}
      maxLength="80" value={customValue} onChange={e => changeOther(e.target.value)}
      placeholder={key === 'restrictions' ? '例如花生、虾' : '填写' + label}/>}
    {field.hint && <div className="pick-tip">{field.hint}</div>}
  </fieldset>;
}

function StepChoices({choices, pick, selected, disabled}) {
  function move(e) {
    const keys = ['ArrowLeft','ArrowRight','ArrowDown','ArrowUp'];
    if (!keys.includes(e.key)) return;
    e.preventDefault();
    const buttons = [...e.currentTarget.querySelectorAll('button')];
    const delta = e.key === 'ArrowRight' || e.key === 'ArrowDown' ? 1 : -1;
    buttons[(buttons.indexOf(e.target) + delta + buttons.length) % buttons.length]?.focus();
  }
  return <div className="step-choices" role="group" aria-label="可选回答" onKeyDown={move}>
    {choices.map((choice, i) => <button key={choice} type="button" disabled={disabled}
      className={'step-choice' + (selected === i ? ' chosen' : '')} onClick={() => pick(i)}>
      <span className="choice-index" aria-hidden="true">{selected === i ? <Glyph name="check"/> : i+1}</span>
      {choice}
    </button>)}
  </div>;
}

function progressLabel(spec) {
  if (spec.type === 'record') return '正在处理训练记录…';
  if (spec.type === 'rule') return '正在更新个人规则…';
  if (spec.initial) return '正在调整草稿…';
  return spec.type === 'form' ? '正在整理本次方案…' : '正在处理选择…';
}

// The card and the message input are siblings. Nothing in the conversation
// becomes modal or inert. One run keeps its local answers while collapsed.
export default function PlanWorkflow({spec, runId, open, setOpenId, busy, onSelect, resolveTool}) {
  const heading = useId(), bodyId = useId(), panel = useRef(null);
  const rec = spec.recommendation, adjusting = !!spec.initial;
  const [values, setValues] = useState(() => spec.initial || rec?.defaults || {});
  const [view, setView] = useState(rec ? 'quick' : 'full');
  const [index, setIndex] = useState(0);
  const [foodChoices, setFoodChoices] = useState(false);
  const [resetId, setResetId] = useState(0);
  const [problem, setProblem] = useState('');
  const [changing, setChanging] = useState(false);
  useEffect(() => {
    if (!changing) return;
    // A second tap in the same spot must not answer the next personal question.
    const timer = setTimeout(() => setChanging(false), 260);
    return () => clearTimeout(timer);
  }, [changing, index]);
  const step = promptStep(spec, view, index, values, foodChoices);
  const {title, fields, current, only, count, next, position, risk, complete, direct, stepComplete} = step;
  const quick = view === 'quick', record = spec.type === 'record';
  const processing = busy === 'selection' || (record && busy === 'training-tool');
  const general = !!rec?.optional.length && view !== 'full' && (!quick || count === 1);
  const canEdit = quick && fields.length < spec.fields.length;
  const unchanged = adjusting && fields.every(f => JSON.stringify(values[f.key]) === JSON.stringify(spec.initial[f.key]));
  const numeric = current.filter(f => f.type === 'number' && !f.options.length);
  const others = current.filter(f => !numeric.includes(f));
  const blocked = !!busy || changing || unchanged || (!risk && (next ? !stepComplete : !complete));

  function move(page) {
    setProblem('');
    if (page !== index) setChanging(true);
    setIndex(page);
    panel.current?.querySelector('.pick-scroll')?.scrollTo(0, 0);
  }
  function changeView(name) {
    setView(name);
    setFoodChoices(false);
    move(0);
  }
  function reset() {
    setValues(old => ({...old, ...rec.defaults}));
    setResetId(n => n + 1);
    setProblem('');
  }
  async function submit(data) {
    if (busy) return;
    setProblem('');
    try { await onSelect(runId, data, view !== 'full', adjusting); }
    catch (error) { setProblem(error.message || '暂时没能提交，请重试。'); }
  }
  function advance(answer) {
    if (busy || changing) return;
    const result = advancePrompt(step, values, answer);
    if (result.payload) return submit(result.payload);
    setValues(old => ({...old, ...answer}));
    move(result.index);
  }
  function answerDirect(i) {
    if (changing) return;
    if (direct === 'restrictions' && i === 1) {
      setFoodChoices(true);
      return setProblem('');
    }
    advance({[direct]: only.type === 'many' ? [only.options[i]] : only.options[i]});
  }
  function field(f) {
    return <PickField key={f.key + resetId} field={f} value={values[f.key]} labelled={!!only}
      update={v => {setValues(old => ({...old, [f.key]: v})); setProblem('');}}/>;
  }
  const choices = direct === 'injury_status'
    ? [next ? '无伤痛' : count > 1 ? '无伤痛，生成方案' : '无伤痛，生成计划', '有伤痛或医嘱限制']
    : [next ? '无过敏、无忌口' : spec.submit === '生成训练和饮食计划' ? '没有，生成方案' : '没有，生成三餐', '有过敏或忌口'];
  const selected = only?.options.indexOf(values[direct]) ?? -1;
  const button = risk ? '查看安全提示' : next ? '下一项' : complete ? spec.submit : '还需确认 ' + step.remaining + ' 项';
  const resume = !open && !adjusting;

  return <div ref={panel} className="prompt-dock" hidden={adjusting && !open}>
    {processing && <div role="status" className="prompt-busy"><span className="spinner"/>{progressLabel(spec)}</div>}
    {resume && !processing && <button type="button" className="resume-picks" aria-expanded="false"
      aria-controls={bodyId} onClick={() => setOpenId(runId)} disabled={!!busy}>
      <span className="resume-state">继续确认{count > 1 && <span> {position + 1}/{count}</span>}</span>
      <span>{title}</span><Glyph name="down"/>
    </button>}
    <section className="prompt-card" id={bodyId} hidden={!open || processing}
      aria-labelledby={heading}>
      <div className="prompt-head">
        {position > 0 && <button type="button" className="prompt-icon previous" aria-label="上一项"
          onClick={() => move(position - 1)} disabled={!!busy}><Glyph name="go"/></button>}
        {count > 1 && <span className="step-count" aria-label={'第 ' + (position + 1) + ' 项，共 ' + count + ' 项'}>{position+1}/{count}</span>}
        <h2 id={heading} aria-live="polite">{title}</h2>
        {canEdit && <button type="button" className="pick-link tune" onClick={() => changeView('edit')} disabled={!!busy || changing}>
          <Glyph name="tune"/>调整条件</button>}
        <button type="button" className="prompt-icon collapse" aria-label="收起确认卡" title="收起确认卡（Esc）" aria-expanded="true"
          aria-controls={bodyId} onClick={() => setOpenId('')} disabled={!!busy}><Glyph name="down"/></button>
      </div>
      {problem && <div role="alert" className="pick-error">{problem}</div>}
      {record ? <TrainingTool docked item={spec.tool} busy={!!busy}
        onResolve={(decision, data) => resolveTool(runId, decision, data)}/> : spec.type !== 'form' ? <div className="pick-scroll">
        <StepChoices choices={spec.options} pick={i => submit({choice:spec.options[i]})} disabled={!!busy}/>
      </div> : <form className="prompt-form" noValidate onSubmit={e => {
        e.preventDefault();
        if (!blocked && !direct && !e.nativeEvent.isComposing) advance();
      }}>
        <div className="pick-scroll" key={view + '-' + position} inert={!!busy || changing || undefined}>
          {rec && !quick && <div className="pick-controls">
            <button type="button" className="pick-link" onClick={() => {reset(); changeView('quick');}}>返回推荐方案</button>
            {Object.keys(rec.defaults).length > 0 && <button type="button" className="pick-link" onClick={reset}>
              {rec.model ? '用 AI 建议填好' : '恢复推荐值'}</button>}
          </div>}
          {adjusting && spec.summary && <div className="pick-summary">{spec.summary}</div>}
          {direct ? <StepChoices choices={choices} selected={selected} disabled={!!busy || changing} pick={answerDirect}/> : <>
            {numeric.length > 0 && <div className="pick-numbers">{numeric.map(field)}</div>}
            {others.map(field)}
          </>}
          {general && <button type="button" className="pick-link refine" disabled={changing} onClick={() => changeView('full')}>
            按身体数据细化<Glyph name="go"/></button>}
        </div>
        {!direct && <footer>
          <span className="pick-tip">{risk ? '暂停普通训练安排。' : unchanged ? '修改条件后即可更新' : spec.note}</span>
          <button type="submit" className="apply-picks" disabled={blocked}>{button}</button>
        </footer>}
      </form>}
    </section>
  </div>;
}
