import React, {useEffect, useId, useRef, useState} from 'react';
import {selectionState, togglePick} from './selection.js';

function PickField({field, value, update}) {
  const [expanded, setExpanded] = useState(false);
  const [editing, setEditing] = useState(false);
  const {key, label, type, options, optional} = field;
  const many = type === 'many', numeric = type === 'number';
  const visible = options.length > 7 && !expanded ? options.slice(0, 6) : options;
  const other = many ? (value || []).find(v => !options.includes(v)) : value;
  const isCustom = editing || (other != null && !options.includes(other) && !numeric);
  const customValue = isCustom ? other || '' : '';
  function changeOther(text) {
    if (!many) return update(text);
    const selected = (value || []).filter(v => options.includes(v) && !field.exclusive.includes(v));
    update(text ? [...selected, text] : selected);
  }
  return <fieldset className={numeric ? 'pick-field numeric' : 'pick-field'}>
    <legend>{label}{optional && <small>选填</small>}</legend>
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

// The native dialog contains all open fields. Closing it keeps choices on this message.
export default function PlanWorkflow({spec, runId, openId, setOpenId, busy, onSelect}) {
  const sheet = useRef(null), heading = useId();
  const rec = spec.recommendation;
  const adjusting = !!spec.initial;
  const [values, setValues] = useState(() => spec.initial || rec?.defaults || {});
  const [view, setView] = useState(rec ? 'quick' : 'full');
  const [foodChoices, setFoodChoices] = useState(false);
  const [resetId, setResetId] = useState(0);
  const [problem, setProblem] = useState('');
  const open = openId === runId;
  useEffect(() => {
    const node = sheet.current;
    if (!node || !open) return;
    node.showModal();
    return () => node.close();
  }, [open]);
  const close = () => { if (!busy) setOpenId(''); };
  async function choose(data) {
    setProblem('');
    try { await onSelect(runId, data, view !== 'full', adjusting); }
    catch (error) { setProblem(error.message); }
  }
  if (spec.type !== 'form') return <section className="quick-card">
    <strong>{spec.title}</strong>
    <div className="pick-grid">{spec.options.map(choice =>
      <button type="button" disabled={busy} key={choice} className="pick" onClick={() => choose({choice})}>{choice}</button>
    )}</div>
    {problem && <div role="alert" className="pick-error">{problem}</div>}
  </section>;

  const quick = view === 'quick';
  const fields = spec.fields.filter(f => quick ? rec.pending.includes(f.key)
    : view === 'full' || !rec.optional.includes(f.key));
  const {complete, risk, payload, remaining} = selectionState({fields}, values);
  const unchanged = adjusting && fields.every(f => JSON.stringify(values[f.key]) === JSON.stringify(spec.initial[f.key]));
  const numeric = fields.filter(f => f.type === 'number' && !f.options.length);
  const others = fields.filter(f => !numeric.includes(f));
  const only = quick && fields.length === 1 && fields[0];
  const oneTap = only && (only.key === 'injury_status' || (only.key === 'restrictions' && !foodChoices));
  const title = oneTap ? only.key === 'injury_status' ? '现在有伤痛或医嘱限制吗？' : '有食物过敏或忌口吗？'
    : quick ? '确认剩下的条件' : spec.title;
  const general = !!rec?.optional.length && view !== 'full';
  const canEdit = rec && fields.length < spec.fields.length;
  function changeView(next) {
    setView(next);
    setProblem('');
    sheet.current?.querySelector('.pick-scroll')?.scrollTo(0, 0);
  }
  function reset() {
    const manual = Object.fromEntries(Object.entries(values).filter(([key]) => !Object.hasOwn(rec.defaults, key)));
    setValues({...manual, ...rec.defaults});
    setResetId(n => n + 1);
    setProblem('');
  }
  function field(f) {
    return <PickField key={f.key + resetId} field={f} value={values[f.key]} update={v => {
      setValues(old => ({...old, [f.key]: v}));
      setProblem('');
    }}/>;
  }
  return <>
    {adjusting ? <button type="button" className="pick-link" onClick={() => setOpenId(runId)}
      disabled={busy} aria-haspopup="dialog" aria-expanded={open}>调整本次条件</button> :
    <button type="button" className="resume-picks" onClick={() => setOpenId(runId)}
      disabled={busy} aria-haspopup="dialog" aria-expanded={open}>
      <span><strong>{title}</strong><small>{rec?.lines.join(' / ') || spec.summary || spec.note}</small></span>
      <b>{busy ? '处理中' : quick ? '继续' : '点选条件'} <span aria-hidden="true">›</span></b>
    </button>}
    <dialog ref={sheet} aria-labelledby={heading} className="pick-sheet"
      onCancel={e => {e.preventDefault(); close();}}
      onClick={e => {if (e.target === sheet.current) close();}}>
      <form noValidate onSubmit={e => {e.preventDefault(); if (complete && !busy && !oneTap && !unchanged) choose(payload);}}>
        <header>
          <div><h2 id={heading}>{title}</h2>
            {!quick && spec.summary && <div className="pick-summary">{spec.summary}</div>}</div>
          <button type="button" className="pick-close" aria-label="稍后选择" disabled={busy} onClick={close}>×</button>
        </header>
        <div className="pick-scroll" inert={busy || undefined}>
          {quick && <section className="pick-preview">
            <div className="pick-controls">
              <strong>{rec.model ? 'AI 建议' : '本次安排'}</strong>
              {canEdit && <button type="button" className="pick-link" onClick={() => changeView('edit')}>调整条件</button>}
            </div>
            {rec.lines.map(line => <div className="pick-line" key={line}>{line.split(' · ').map((part, i) =>
              <span key={i}>{part}</span>)}</div>)}
            {spec.context && <div className="pick-tip">{spec.context}</div>}
            {general && <div className="pick-tip">先给三餐搭配，不估算个人热量。
              <button type="button" className="pick-link" onClick={() => changeView('full')}>按身体数据细化</button></div>}
          </section>}
          {!quick && spec.context && <div className="pick-tip">{spec.context}</div>}
          {rec && !quick && <div className="pick-controls">
            <button type="button" className="pick-link" onClick={() => {reset(); changeView('quick');}}>返回推荐方案</button>
            {Object.keys(rec.defaults).length > 0 &&
              <button type="button" className="pick-link" onClick={reset}>{rec.model ? '用 AI 建议填好' : '恢复推荐值'}</button>}
          </div>}
          {numeric.length > 0 && <div className="pick-numbers">{numeric.map(field)}</div>}
          {!oneTap && others.map(field)}
          {general && !quick && <button type="button" className="pick-link"
            onClick={() => changeView('full')}>添加身体数据，细化三餐</button>}
        </div>
        <footer>
          {problem ? <div className="pick-error" role="alert">{problem}</div> :
            <div role="status" className="pick-tip">{risk ? '暂停普通训练安排，先查看安全提示。' : spec.note}</div>}
          {oneTap ? <>
            <button type="button" disabled={busy} className="apply-picks" onClick={() => choose({
              [only.key]: only.type === 'many' ? [only.options[0]] : only.options[0]})}>
              {busy ? '正在处理…' : only.key === 'injury_status' ? '无伤痛，生成计划' : '无过敏、无忌口，生成三餐'}
            </button>
            <button type="button" className="secondary-pick" disabled={busy}
              onClick={() => only.key === 'injury_status' ? choose({injury_status: only.options[1]}) : setFoodChoices(true)}>
              {only.key === 'injury_status' ? only.options[1] : '有过敏或忌口'}
            </button>
          </> : <button type="submit" className="apply-picks" disabled={!complete || busy || unchanged}>
            {busy ? '正在处理…' : risk ? '查看安全提示' : complete ? spec.submit : '还需确认 ' + remaining + ' 项'}
          </button>}
        </footer>
      </form>
    </dialog>
  </>;
}
