import React, {useState} from 'react';

const sports = {fitness: '健身', badminton: '羽毛球', basketball: '篮球'};

function RecordPicks({label, choices, value, onChange, unit = ''}) {
  return <div className="record-picks">
    <strong>{label}</strong>
    <div className="pick-grid log-picks" role="group" aria-label={label}>
      {choices.map(v => <button type="button" className="pick" key={v}
        aria-pressed={Number(value) === v} onClick={() => onChange(v)}>{v}{unit}</button>)}
    </div>
  </div>;
}

export function TrainingTool({item, busy, onResolve, docked = false}) {
  const [minutes, setMinutes] = useState(item.minutes ?? '');
  const [difficulty, setDifficulty] = useState(item.difficulty ?? '');
  const [notes, setNotes] = useState(item.notes ?? '');
  const [editing, setEditing] = useState(false);
  if (item.status !== 'pending') {
    return <span className="tag">{item.status === 'executed' ? '训练记录已保存' : '操作已取消'}</span>;
  }
  const valid = (value, max) => Number.isInteger(Number(value)) && value >= 1 && value <= max;
  const complete = valid(minutes, 600) && valid(difficulty, 10);
  const summary = [minutes && minutes + ' 分钟', difficulty && '难度 ' + difficulty + '/10'].filter(Boolean);
  return <form className="training-tool" onSubmit={event => {
    event.preventDefault();
    if (complete && !busy) onResolve('confirm', {minutes: Number(minutes), difficulty: Number(difficulty), notes});
  }}>
    <div className={docked ? 'record-body' : ''}>
    <div className="section-head"><strong>{docked && summary.length ? summary.join(' · ') : '记录' + sports[item.sport] + '训练'}</strong>
      <button type="button" className="pick-link" disabled={busy}
        onClick={() => setEditing(!editing)}>{editing ? '收起' : '修改或添加备注'}</button>
    </div>
    {!docked && item.detail_summary && <p>{item.detail_summary}</p>}
    {!docked && summary.length > 0 && <p className="record-summary">{summary.join(' · ')}</p>}
    {editing ? <>
      <div className="form-grid">
        <label className="field">实际时长（分钟）<input type="number" inputMode="numeric" min="1" max="600" required value={minutes} onChange={e => setMinutes(e.target.value)} /></label>
        <label className="field">主观难度（1–10）<input type="number" inputMode="numeric" min="1" max="10" required value={difficulty} onChange={e => setDifficulty(e.target.value)} /></label>
      </div>
      <label className="field">备注（选填）<textarea rows={2} maxLength={2000} value={notes} onChange={e => setNotes(e.target.value)} /></label>
    </> : <>
      {notes && <p className="record-note">{notes}</p>}
      {(!valid(minutes, 600) || (!docked && item.minutes == null)) && <RecordPicks label="实际时长" choices={[15, 20, 30, 45, 60]}
        unit=" 分钟" value={minutes} onChange={setMinutes}/>}
      {(docked ? valid(minutes,600) && !valid(difficulty,10) : item.difficulty == null || !valid(difficulty,10)) && <RecordPicks label="主观难度（1–10）"
        choices={Array.from({length: 10}, (_, i) => i + 1)} value={difficulty} onChange={setDifficulty}/>}
    </>}
    </div>
    <div className="training-tool-actions">
      <button className="button primary" disabled={busy || !complete}>确认保存训练</button>
      <button className="button secondary" type="button" disabled={busy} onClick={() => onResolve('cancel')}>取消记录</button>
    </div>
  </form>;
}
