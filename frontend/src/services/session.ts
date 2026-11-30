const bearerKey = 'ai-slice-access-token';
const localSessionKey = 'content-studio-local-session';
const accountKey = 'content-studio-local-account';
export const sessionChange = 'slice-session-change';

export const localLoginAvailable = import.meta.env.DEV &&
  ['localhost', '127.0.0.1', '[::1]'].includes(window.location.hostname);

let pendingAccount: { session: string; request: Promise<string> } | undefined;

export function sessionToken() {
  return sessionStorage.getItem(bearerKey);
}

export function isLocalSession() {
  return localLoginAvailable && Boolean(sessionStorage.getItem(localSessionKey));
}

export function hasSession() {
  return isLocalSession() || Boolean(sessionToken());
}

export function setSessionToken(token: string | null) {
  sessionStorage.removeItem(localSessionKey);
  if (token) sessionStorage.setItem(bearerKey, token);
  else sessionStorage.removeItem(bearerKey);
  window.dispatchEvent(new Event(sessionChange));
}

export function enterLocalSession() {
  if (!localLoginAvailable) return;
  sessionStorage.removeItem(bearerKey);
  sessionStorage.setItem(localSessionKey, crypto.randomUUID());
  window.dispatchEvent(new Event(sessionChange));
}

export function rejectBearer(token: string | null) {
  if (!token || token !== sessionToken()) return;
  if (isLocalSession()) sessionStorage.removeItem(bearerKey);
  else setSessionToken(null);
}

async function getLocalAccountToken(session: string) {
  let account = localStorage.getItem(accountKey);
  if (!account) {
    account = JSON.stringify({
      username: 'preview_' + crypto.randomUUID().replaceAll('-', ''),
      password: crypto.randomUUID(),
    });
    localStorage.setItem(accountKey, account);
  }

  const request = (operation: 'login' | 'register') => fetch('/api/v1/auth/' + operation, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: account,
    signal: AbortSignal.timeout(8000),
  });

  let response = await request('login');
  if (response.status === 401) {
    response = await request('register');
    if (response.status === 409) response = await request('login');
  }
  if (!response.ok) throw new Error('无法连接本地后端会话，请检查服务和鉴权配置。');
  const { access_token: token } = await response.json() as { access_token?: string };
  if (!token || sessionStorage.getItem(localSessionKey) !== session) {
    throw new Error('本地会话已结束，请重新进入。');
  }
  sessionStorage.setItem(bearerKey, token);
  return token;
}

export async function bearerToken() {
  const token = sessionToken();
  if (token || !isLocalSession()) return token;
  const session = sessionStorage.getItem(localSessionKey)!;
  if (pendingAccount?.session !== session) {
    const request = getLocalAccountToken(session).finally(() => {
      if (pendingAccount?.session === session) pendingAccount = undefined;
    });
    pendingAccount = { session, request };
  }
  return pendingAccount.request;
}
