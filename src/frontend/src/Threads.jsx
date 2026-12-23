import React, {useState} from 'react';
import {Glyph} from './CoachUI.jsx';

function groupName(iso) {
  const today = new Date(), date = new Date(iso);
  const elapsedDays = Math.round((today.setHours(0,0,0,0) - date.setHours(0,0,0,0)) / 86400000);
  return elapsedDays <= 0 ? '今天' : elapsedDays === 1 ? '昨天' : elapsedDays < 7 ? '近七天' : '更早';
}

function ThreadRow({item, selected, disabled, onPick, onRename}) {
  const [editing, setEditing] = useState(false);
  const [value, setValue] = useState(item.title);
  if (editing) return <form className="thread-edit" onSubmit={async e => {
    e.preventDefault();
    if (!disabled && value.trim() && (value.trim() === item.title || await onRename(item.id, value.trim()))) {
      setEditing(false);
    }
  }}>
    <input autoFocus aria-label="对话名称" value={value} maxLength={60}
      onKeyDown={e => {
        if (e.key === 'Escape' && !e.nativeEvent.isComposing) {
          e.preventDefault();
          setEditing(false);
        }
      }} onChange={e => setValue(e.target.value)}/>
    <button type="submit" aria-label="保存对话名称" disabled={disabled || !value.trim()}><Glyph name="check"/></button>
    <button type="button" aria-label="取消改名" disabled={disabled} onClick={() => setEditing(false)}><Glyph name="close"/></button>
  </form>;
  return <div className={'thread-row' + (selected ? ' current' : '')}>
    <button type="button" className="thread-select" title={item.title} aria-current={selected ? 'true' : undefined}
      disabled={disabled} onClick={() => onPick(item.id)}><span>{item.title}</span></button>
    <button type="button" className="thread-rename" disabled={disabled} title="重命名"
      aria-label={'重命名 ' + item.title} onClick={() => {setValue(item.title);setEditing(true)}}><Glyph name="edit"/></button>
  </div>;
}

export default function Threads({items, current, busy, open, rename}) {
  const [query, setQuery] = useState('');
  const [searching, setSearching] = useState(false);
  function pick(id) {
    setQuery('');
    setSearching(false);
    open(id);
  }
  const matches = items.filter(it => it.title.toLowerCase().includes(query.trim().toLowerCase()));
  return <section className="thread-list" aria-label="历史对话">
    <div className="thread-actions">
      <button className="thread-new" onClick={() => pick('new')} disabled={busy}>
        <svg className="ui-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" aria-hidden="true"><path d="M12 5v14M5 12h14"/></svg>
        新对话
      </button>
      <button className="thread-find" aria-label="搜索对话标题" aria-expanded={searching}
        onClick={() => {setQuery(''); setSearching(!searching)}}><Glyph name={searching ? 'close' : 'search'}/></button>
    </div>
    {searching && <input autoFocus type="search" className="thread-query" placeholder="搜索对话标题" aria-label="按标题搜索"
      value={query} onChange={e => setQuery(e.target.value)} onKeyDown={e => {
        if (e.key === 'Escape' && !e.nativeEvent.isComposing) {e.preventDefault();setQuery('');setSearching(false)}
      }}/>}
    <div className="thread-scroll">
      {matches.map((item, i) => <React.Fragment key={item.id}>
        {(!i || groupName(item.updated_at) !== groupName(matches[i-1].updated_at)) &&
          <h3>{groupName(item.updated_at)}</h3>}
        <ThreadRow item={item} selected={item.id===current} disabled={busy} onPick={pick} onRename={rename}/>
      </React.Fragment>)}
      {!matches.length && <p>{query ? '没有匹配的对话' : '发出第一条消息后，对话会保存在这里。'}</p>}
    </div>
  </section>;
}
