import { useSyncExternalStore, useState } from 'react';
import type { FormEvent, ReactNode } from 'react';
import { authenticate, apiMessage } from '../services/api';
import { enterLocalSession, hasSession, localLoginAvailable, sessionChange } from '../services/session';
import StudioIcon from './StudioIcon';

function subscribe(update: () => void) {
  window.addEventListener(sessionChange, update);
  return () => window.removeEventListener(sessionChange, update);
}

export default function SessionGate({ children }: { children: ReactNode }) {
  const signedIn = useSyncExternalStore(subscribe, hasSession);
  const [mode, setMode] = useState<'login' | 'register'>('login');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  if (signedIn) return children;

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    const fields = new FormData(event.currentTarget);
    setBusy(true);
    setError('');
    try {
      await authenticate(mode, String(fields.get('username')), String(fields.get('password')));
    } catch (problem) {
      setError(apiMessage(problem, '无法完成登录，请检查账号或服务状态。'));
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="studio-login">
      <section className="surface login-panel panel-enter">
        <span className="brand-mark"><StudioIcon name="studio" /></span>
        <h1>内容工坊</h1>
        <p className="muted">视频裁切与图文生产工作台</p>
        {localLoginAvailable ? (
          <button type="button" className="btn-primary" onClick={enterLocalSession}>使用本地预览账号</button>
        ) : (
          <form className="form-stack" onSubmit={submit}>
            <label>用户名<input name="username" autoComplete="username" minLength={3} maxLength={64} required /></label>
            <label>密码<input name="password" type="password" autoComplete={mode === 'login' ? 'current-password' : 'new-password'}
              minLength={8} maxLength={128} required /></label>
            {error && <p role="alert" className="form-error">{error}</p>}
            <button className="btn-primary" disabled={busy}>{busy ? '正在提交…' : mode === 'login' ? '登录' : '注册'}</button>
            <button type="button" className="btn-quiet" disabled={busy} onClick={() => {
              setError('');
              setMode(mode === 'login' ? 'register' : 'login');
            }}>{mode === 'login' ? '创建账号' : '返回登录'}</button>
          </form>
        )}
      </section>
    </main>
  );
}
