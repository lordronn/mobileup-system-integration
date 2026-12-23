import { ArrowRight, BadgeCheck, ClipboardCheck, Shield, UserRound } from 'lucide-react';
import { useRef, useState } from 'react';
import type { FormEvent } from 'react';
import { errorMessage } from './api';
import { ErrorNotice, Notice, Spinner } from './ui';

export function Brand() {
  return <div className="brand"><span className="brand-mark"><BadgeCheck size={26} strokeWidth={2} aria-hidden="true" /></span><span>Сертификаты<small>Сервис выдачи</small></span></div>;
}

export function Login({ login, message }: { login: (username: string, password: string) => Promise<void>; message?: string }) {
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const locked = useRef(false);
  const passwordField = useRef<HTMLInputElement>(null);
  function chooseAccount(name: string) {
    setUsername(name);
    passwordField.current?.focus();
  }
  async function submit(event: FormEvent) {
    event.preventDefault();
    if (locked.current) return;
    locked.current = true;
    setBusy(true);
    setError('');
    try { await login(username, password); }
    catch (cause) { setError(errorMessage(cause)); }
    finally { locked.current = false; setBusy(false); }
  }
  return <main className="login-layout">
    <aside className="login-side">
      <Brand />
      <div className="login-intro">
        <div className="login-art" aria-hidden="true"><div className="paper-back" /><div className="paper-front"><BadgeCheck size={58} strokeWidth={1.2} /><div /><div /><div /></div><span className="paper-check"><ClipboardCheck size={29} /></span></div>
        <h1>Реестр<br /> сертификатов</h1>
        <p>Создавайте задания на выдачу, отслеживайте результат и восстанавливайте обмен с внешней системой.</p>
      </div>
      <div className="login-footer"><Shield size={16} aria-hidden="true" /> Демонстрационный стенд</div>
    </aside>
    <section className="login-main">
      <div className="login-form">
        <div className="login-heading"><h2>Вход в систему</h2><p>Войдите под своей демонстрационной учётной записью.</p></div>
        {message && <Notice>{message}</Notice>}
        {error && <ErrorNotice message={error} />}
        <form onSubmit={submit} className="form-stack">
          <label>Имя пользователя<input autoComplete="username" name="username" value={username} onChange={e => setUsername(e.target.value)} placeholder="Например, user01" required /></label>
          <label>Пароль<input ref={passwordField} autoComplete="current-password" name="password" type="password" value={password} onChange={e => setPassword(e.target.value)} placeholder="Пароль стенда" required /></label>
          <button className="button primary full" disabled={busy}>{busy ? 'Входим…' : 'Войти'}<ArrowRight size={19} aria-hidden="true" /></button>
        </form>
        <div className="demo-accounts">
          <h3>Демо-аккаунты</h3><p>Выберите имя для быстрого входа. Пароль задан при запуске стенда.</p>
          <div className="account-group"><UserRound size={17} aria-hidden="true" /><div><strong>Инициаторы</strong><small>user01–user16</small></div><button className="button small" onClick={() => chooseAccount('user01')}>user01</button><button className="button small" onClick={() => chooseAccount('user02')}>user02</button></div>
          <div className="account-group"><Shield size={17} aria-hidden="true" /><div><strong>Операторы</strong><small>operator01–operator04</small></div><button className="button small" onClick={() => chooseAccount('operator01')}>operator01</button></div>
        </div>
      </div>
    </section>
  </main>;
}
export function SessionLoading({ message, retry }: { message?: string; retry?: () => void }) {
  return <main className="session-loading"><Brand />{message ? <ErrorNotice message={message}><button className="button" onClick={retry}>Повторить</button></ErrorNotice> : <Spinner label="Проверяем сеанс…" />}</main>;
}
