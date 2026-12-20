import React, {useState} from 'react';

const sports = {fitness: '健身', badminton: '羽毛球', basketball: '篮球'};

export function TrainingTool({item, busy, onResolve}) {
  const [minutes, setMinutes] = useState(item.minutes ?? '');
  const [difficulty, setDifficulty] = useState(item.difficulty ?? '');
  const [notes, setNotes] = useState(item.notes ?? '');

  if (item.status !== 'pending') {
    return <span className="tag">{item.status === 'executed' ? '训练记录已保存' : '操作已取消'}</span>;
  }

  return <form className="training-tool" onSubmit={event => {
    event.preventDefault();
    onResolve('confirm', {minutes: Number(minutes), difficulty: Number(difficulty), notes});
  }}>
    <div className="section-head"><strong>记录{sports[item.sport]}训练</strong><span className="tag caution">待确认</span></div>
    {item.detail_summary && <p>{item.detail_summary}</p>}
    <div className="form-grid">
      <label className="field">实际时长（分钟）<input type="number" min="1" max="600" required value={minutes} onChange={e => setMinutes(e.target.value)} /></label>
      <label className="field">主观难度（1–10）<input type="number" min="1" max="10" required value={difficulty} onChange={e => setDifficulty(e.target.value)} /></label>
    </div>
    <label className="field">备注（选填）<textarea rows={2} maxLength={2000} value={notes} onChange={e => setNotes(e.target.value)} /></label>
    <div className="training-tool-actions">
      <button className="button primary" disabled={!!busy}>确认保存训练</button>
      <button className="button secondary" type="button" disabled={!!busy} onClick={() => onResolve('cancel')}>取消记录</button>
    </div>
  </form>;
}
