import React, {useState} from 'react';
import {api} from './api.js';

export default function MobilePairing() {
  const [notice,setNotice]=useState(''),[error,setError]=useState(''),[busy,setBusy]=useState(false);
  async function revoke() {
    setBusy(true);setError('');setNotice('');
    try {
      await api('/auth/mobile/revoke',{method:'POST'});
      setNotice('所有小程序设备已退出，可使用网页账号密码重新登录。');
    } catch(e){setError(e.message)} finally{setBusy(false)}
  }
  return <section className="profile-details">
    <h3>微信小程序登录</h3>
    <p className="muted">小程序使用与网页相同的账号密码，共用训练数据。设备会话24小时有效。当前HTTP入口仅供内部测试，请使用测试账号。</p>
    <button type="button" className="button" disabled={busy} onClick={revoke}>退出所有小程序设备</button>
    {notice&&<p role="status">{notice}</p>}
    {error&&<p role="alert">{error}</p>}
  </section>;
}
