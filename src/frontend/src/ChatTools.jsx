import React from 'react';
import {LineChart} from './Training.jsx';

const mealNames = {breakfast:'早餐', lunch:'午餐', dinner:'晚餐'};
const videoStatus = {preview:'演示模式提供搜索入口。', unavailable:'视频服务暂时不可用，可到平台继续搜索。', empty:'暂无匹配的教学视频，可到平台调整搜索词。'};

export default function ChatTools({items = [], onGrowth, pickingTrend}) {
  return items.filter(item => item.result).map(({name, result}, index) => {
    const key = name + '-' + index;
    if (name === 'get_training_trend') {
      if (result.status === 'unavailable' || (pickingTrend && result.status === 'ambiguous')) return null;
      const title = result.label || result.exercise || '训练趋势';
      return <section className="chat-tool-card" key={key}>
        <div className="section-head"><h3>{title}</h3><span className="muted">近 {result.days} 天</span></div>
        {result.status === 'ambiguous' && <p>可选动作：{result.choices.join('、')}</p>}
        {result.status === 'ok' && <LineChart title="训练记录" points={result.points} valueKey={result.metric} unit={result.metric === 'weight_kg' ? ' kg' : ''}/>}
        {result.status === 'empty' && <p className="muted">{result.metric === 'score' ? '这段时间没有可比较的完成度评分。' : '这段时间没有符合条件的记录。'}</p>}
        <button className="text-link" type="button" onClick={onGrowth}>打开完整训练趋势 ↗</button>
      </section>;
    }
    if (name === 'search_tutorial_videos' && result.search_url) {
      return <section className="chat-tool-card" key={key}>
        <div className="section-head"><h3>教学视频</h3><span className="muted">{result.source}</span></div>
        {result.items?.length ? <ul className="tool-link-list">{result.items.map(item => <li key={item.url}>
          <a href={item.url} target="_blank" rel="noreferrer">{item.title} ↗</a>
          {item.author && <small>{item.author}</small>}
        </li>)}</ul> : <p className="muted">{videoStatus[result.status]}</p>}
        {result.search_url && <a href={result.search_url} target="_blank" rel="noreferrer">在哔哩哔哩搜索 ↗</a>}
      </section>;
    }
    if (name === 'suggest_training_meal' && result.groups) {
      return <section className="chat-tool-card" key={key}>
        <h3>训练{mealNames[result.meal]}搭配</h3>
        <dl className="tool-meal">{result.groups.map(group => <div key={group.label}>
          <dt>{group.label}</dt><dd>{group.foods.join(' 或 ')}</dd>
        </div>)}</dl>
        <a href={result.source_url} target="_blank" rel="noreferrer">参考中国居民膳食指南 ↗</a>
      </section>;
    }
    return null;
  });
}
