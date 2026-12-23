import { ClipboardList, FileBarChart2, ListChecks, LogOut, Plus, TriangleAlert, UserRound } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import { BrowserRouter, Link, Navigate, NavLink, Route, Routes, useLocation } from 'react-router-dom';
import { errorMessage } from './api';
import { InitiatorDetail, NewJobPage } from './Initiator';
import { JobsList, ProblemsList } from './Lists';
import { Brand, Login, SessionLoading } from './Login';
import { OperatorJob, OperatorProblem } from './Operator';
import { SessionProvider, useSession } from './session';
import { ErrorNotice } from './ui';
import { loadIntent } from './intent';

function Workspace() {
  const { session, logout } = useSession();
  const operator = session.user.role === 'OPERATOR';
  const home = operator ? '/ops/problems' : '/jobs';
  const { pathname } = useLocation();
  const main = useRef<HTMLElement>(null);
  const [logoutError, setLogoutError] = useState('');
  const [loggingOut, setLoggingOut] = useState(false);
  const pending = !operator && loadIntent(session.user.username);

  useEffect(() => {
    window.scrollTo(0, 0);
    main.current?.focus({ preventScroll: true });
  }, [pathname]);

  async function exit() {
    setLoggingOut(true); setLogoutError('');
    try { await logout(); }
    catch (cause) { setLogoutError(errorMessage(cause)); }
    finally { setLoggingOut(false); }
  }
  return <div className="workspace">
    <a className="skip-link" href="#main-content">Перейти к содержимому</a>
    <aside className="sidebar" aria-label="Навигация рабочего пространства">
      <Link className="brand-link" to={home}><Brand /></Link>
      <div className="workspace-nav">
        <p className="nav-label">{operator ? 'Операционный контроль' : 'Рабочий раздел'}</p>
        <nav aria-label="Основное меню">
          {operator ? <>
            <NavLink to="/ops/problems"><TriangleAlert size={20} aria-hidden="true" /><span>Очередь проблем</span></NavLink>
            <NavLink to="/ops/jobs"><ListChecks size={20} aria-hidden="true" /><span>Задания</span></NavLink>
          </> : <>
            <NavLink to="/jobs" end className={({ isActive }) => isActive || (pathname.startsWith('/jobs/') && pathname !== '/jobs/new') ? 'active' : ''}><ClipboardList size={20} aria-hidden="true" /><span>Мои задания</span></NavLink>
            <NavLink to="/jobs/new"><Plus size={20} aria-hidden="true" /><span>{pending ? 'Восстановить создание' : 'Новое задание'}</span></NavLink>
            <NavLink to="/report"><FileBarChart2 size={20} aria-hidden="true" /><span>Отчёт о выдаче</span></NavLink>
          </>}
        </nav>
      </div>
      <div className="sidebar-bottom">
        <span className="environment"><span /> Демо-стенд</span>
      </div>
    </aside>
    <div className="workspace-content">
      <header className="topbar">
        <div className="topbar-title">{operator ? 'Операторский кабинет' : 'Кабинет инициатора'}</div>
        <div className="account"><div className="avatar"><UserRound size={20} aria-hidden="true" /></div><div><strong>{session.user.displayName}</strong><small>{session.user.username} · {operator ? 'Оператор' : 'Инициатор'}</small></div></div>
        <button type="button" className="button logout" onClick={() => void exit()} disabled={loggingOut}><LogOut size={18} aria-hidden="true" /><span>Выйти</span></button>
      </header>
      <main id="main-content" className="main-content" ref={main} tabIndex={-1}>
        {logoutError && <ErrorNotice message={'Не удалось завершить сеанс. ' + logoutError} />}
        <Routes>
          {operator ? <>
            <Route path="/ops/problems" element={<ProblemsList />} />
            <Route path="/ops/problems/:id" element={<OperatorProblem />} />
            <Route path="/ops/jobs" element={<JobsList operator />} />
            <Route path="/ops/jobs/:id" element={<OperatorJob />} />
          </> : <>
            <Route path="/jobs" element={<JobsList />} />
            <Route path="/jobs/new" element={<NewJobPage />} />
            <Route path="/jobs/:id" element={<InitiatorDetail />} />
            <Route path="/report" element={<JobsList report />} />
          </>}
          <Route path="*" element={<Navigate replace to={home} />} />
        </Routes>
      </main>
    </div>
  </div>;
}

export function App() {
  return <BrowserRouter><SessionProvider
    loginScreen={(login, message) => <Login login={login} message={message} />}
    loadingScreen={(message, retry) => <SessionLoading message={message} retry={retry} />}
  ><Workspace /></SessionProvider></BrowserRouter>;
}
