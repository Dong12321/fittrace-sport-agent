import React, {memo} from 'react';
import {marked} from 'marked';

// Parse Markdown into React nodes only. The model cannot insert DOM, remote images or scripts.
function inline(tokens, depth = 0) {
  if (depth > 16) return tokens.map(t => t.raw).join('');
  return tokens.map((t, i) => {
    const body = t.tokens ? inline(t.tokens, depth+1) : t.text;
    switch(t.type) {
      case 'strong': return <strong key={i}>{body}</strong>;
      case 'em': return <em key={i}>{body}</em>;
      case 'del': return <del key={i}>{body}</del>;
      case 'codespan': return <code key={i}>{t.text}</code>;
      case 'br': return <br key={i}/>;
      case 'link': return /^https?:\/\//i.test(t.href) ?
        <a key={i} href={t.href} target="_blank" rel="noopener noreferrer nofollow">{body}</a> : <span key={i}>{body}</span>;
      case 'image': return t.text;
      default: return <React.Fragment key={i}>{body ?? t.raw}</React.Fragment>;
    }
  });
}

function blocks(tokens, depth = 0) {
  if (depth > 12) return tokens.map(t => t.raw).join('');
  return tokens.map((t,i) => {
    switch(t.type) {
      case 'space': return null;
      case 'hr': return <hr key={i}/>;
      case 'heading': {
        const Tag = t.depth <= 2 ? 'h3' : 'h4';
        return <Tag key={i}>{inline(t.tokens)}</Tag>;
      }
      case 'list': {
        const Tag = t.ordered ? 'ol' : 'ul';
        return <Tag key={i} start={t.ordered ? t.start : undefined}>
          {t.items.map((row,j) => <li key={j}>{row.task && (row.checked ? '☑ ' : '☐ ')}{blocks(row.tokens,depth+1)}</li>)}
        </Tag>;
      }
      case 'blockquote': return <blockquote key={i}>{blocks(t.tokens,depth+1)}</blockquote>;
      case 'table': return <div className="reply-table" key={i} tabIndex={0} role="region" aria-label="回答表格">
        <table>
          <thead><tr>{t.header.map((cell,j) => <th key={j} scope="col">{inline(cell.tokens)}</th>)}</tr></thead>
          <tbody>{t.rows.map((row,j) => <tr key={j}>{row.map((cell,k) =>
            <td key={k} style={{textAlign: t.align[k] || undefined}}>{inline(cell.tokens)}</td>)}</tr>)}</tbody>
        </table>
      </div>;
      case 'code': return <pre key={i}><code>{t.text}</code></pre>;
      case 'text': return <React.Fragment key={i}>{t.tokens ? inline(t.tokens) : t.text}</React.Fragment>;
      default: return <p key={i}>{t.tokens ? inline(t.tokens) : t.raw}</p>;
    }
  });
}

export const AnswerText = memo(function AnswerText({text = ''}) {
  let body;
  try {
    body = blocks(marked.lexer(text, {gfm:true, breaks:true}));
  } catch {
    body = <p>{text}</p>;
  }
  return <div className="answer-text rich-answer">{body}</div>;
});
