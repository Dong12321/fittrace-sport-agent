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
