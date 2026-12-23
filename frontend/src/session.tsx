import { createContext, useCallback, useContext, useEffect, useState } from 'react';
import type { ReactNode } from 'react';
import { api, errorMessage } from './api';
import type { User } from './api';

const tokenKey = 'certificates.session';
type Session = { token: string; user: User };
type SessionContext = {
  session: Session;
  request: <T>(path: string, options?: { method?: 'GET' | 'POST'; body?: unknown; signal?: AbortSignal }) => Promise<T>;
  logout: () => Promise<void>;
};
const Context = createContext<SessionContext | null>(null);

type State = { kind: 'loading' } | { kind: 'login'; message?: string } | { kind: 'ready'; session: Session } | { kind: 'unavailable'; message: string };

export function SessionProvider({
  children, loginScreen, loadingScreen,
}: {
  children: ReactNode;
  loginScreen: (login: (username: string, password: string) => Promise<void>, message?: string) => ReactNode;
  loadingScreen: (message?: string, retry?: () => void) => ReactNode;
}) {
  const [state, setState] = useState<State>({ kind: 'loading' });
  const [rev, setRev] = useState(0);

  const invalidate = useCallback((token: string, message = 'Срок действия сеанса истёк. Войдите снова.') => {
    if (sessionStorage.getItem(tokenKey) !== token) return;
    sessionStorage.removeItem(tokenKey);
    setState({ kind: 'login', message });
  }, []);

  useEffect(() => {
    const token = sessionStorage.getItem(tokenKey);
    if (!token) {
      setState({ kind: 'login' });
      return;
    }
    const controller = new AbortController();
    setState({ kind: 'loading' });
    api<User>('/session', { token, onUnauthorized: () => invalidate(token), signal: controller.signal })
      .then(user => {
        if (!controller.signal.aborted) setState({ kind: 'ready', session: { token, user } });
      })
      .catch(error => {
        if (!controller.signal.aborted && sessionStorage.getItem(tokenKey) === token) {
          setState({ kind: 'unavailable', message: errorMessage(error) });
        }
      });
    return () => controller.abort();
  }, [rev, invalidate]);

  const login = async (username: string, password: string) => {
    const session = await api<Session>('/session', {
      method: 'POST', body: { username: username.trim(), password },
    });
    sessionStorage.setItem(tokenKey, session.token);
    setState({ kind: 'ready', session });
  };

  if (state.kind === 'loading') return loadingScreen();
  if (state.kind === 'unavailable') return loadingScreen(state.message, () => setRev(value => value + 1));
  if (state.kind === 'login') return loginScreen(login, state.message);
  return <Authenticated key={state.session.token} session={state.session} invalidate={invalidate}>
    {children}
  </Authenticated>;
}

function Authenticated({ session, invalidate, children }: {
  session: Session;
  invalidate: (token: string, message?: string) => void;
  children: ReactNode;
}) {
  const request = useCallback<SessionContext['request']>((path, options) => api(path, {
    ...options, token: session.token, onUnauthorized: () => invalidate(session.token),
  }), [session.token, invalidate]);

  async function logout() {
    await api('/session', { token: session.token, method: 'DELETE', onUnauthorized: () => invalidate(session.token, '') });
    invalidate(session.token, '');
  }

  return <Context.Provider value={{ session, request, logout }}>{children}</Context.Provider>;
}

export function useSession() {
  const context = useContext(Context);
  if (!context) throw new Error('Session required');
  return context;
}
