export function submitAuth(mode, {username,password}, inviteCode) {
  const body={username,password};
  if(mode==='register'&&inviteCode!==undefined)body.invite_code=inviteCode;
  return api(`/auth/${mode}`,{method:'POST',body:JSON.stringify(body)});
}

export async function api(path, options = {}) {
  const response = await fetch(`/api${path}`, {
    credentials: 'same-origin',
    ...options,
    headers: {...(options.body instanceof FormData ? {} : {'Content-Type': 'application/json'}), ...options.headers},
  });
  const body = await response.json().catch(() => null);
  if (!response.ok) {
    const detail = body?.detail;
    const message = typeof detail === 'string' ? detail : detail ? JSON.stringify(detail) : `请求失败 (${response.status})`;
    const error = new Error(message);
    error.run_id = body?.run_id;
    error.status = response.status;
    throw error;
  }
  return body;
}

function eventReader(onUpdate) {
  let pending = '', result;
  return {
    push(part) {
      pending = (pending + part).replace(/\r\n/g, '\n');
      let end;
      while ((end = pending.indexOf('\n\n')) !== -1) {
        const frame = pending.slice(0, end);
        pending = pending.slice(end + 2);
        if (!frame || frame[0] === ':') continue;
        const lines = frame.split('\n');
        const event = lines[0].slice(7);
        const data = JSON.parse(lines[1].slice(6));
        if (event === 'error') throw Object.assign(new Error(data.detail), data);
        if (event === 'done') result = data;
        else if (!result) onUpdate(event, data);
      }
    },
    finish() {
      if (!result) throw new Error('连接提前结束，请先刷新核对结果。');
      return result;
    }
  };
}

export async function chatStream(body, signal, onUpdate) {
  const response = await fetch('/api/chat/stream', {
    method:'POST', signal, credentials:'same-origin', body:JSON.stringify(body),
    headers:{'Content-Type':'application/json', Accept:'text/event-stream'}
  });
  if (!response.ok) {
    const data = await response.json().catch(()=>null);
    throw Object.assign(new Error(typeof data?.detail==='string'?data.detail:'请求失败 ('+response.status+')'), {status:response.status});
  }
  const events = eventReader(onUpdate);
  const reader = response.body.getReader(), decoder = new TextDecoder();
  try {
    while (true) {
      const {done,value} = await reader.read();
      if (done) break;
      events.push(decoder.decode(value,{stream:true}));
    }
    events.push(decoder.decode());
    return events.finish();
  } catch (error) {
    await reader.cancel().catch(()=>{});
    throw error;
  } finally {
    reader.releaseLock();
  }
}
