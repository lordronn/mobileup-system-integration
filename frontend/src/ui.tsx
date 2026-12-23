import { AlertCircle, ArrowLeft, CheckCircle2, ChevronLeft, ChevronRight, Circle, Clock3, FileText, LoaderCircle, RefreshCw, ShieldCheck, XCircle } from 'lucide-react';
import type { ReactNode } from 'react';
import { Link } from 'react-router-dom';
import type { History, Job, JobStatus, Problem, ProblemKind, ProblemState } from './api';

export const statuses: Record<JobStatus, string> = {
  QUEUED: 'Принято приложением',
  ACCEPTED: 'Принято внешней системой',
  ISSUED: 'Выполнено',
  REJECTED: 'Отказано внешней системой',
};
export const problemKinds: Record<ProblemKind, string> = {
  DELIVERY: 'Доставка', DELAY: 'Задержка результата',
  RECONCILIATION: 'Сверка', PROTOCOL: 'Нарушение протокола',
  CONFLICT: 'Расхождение данных', INBOUND: 'Входящее сообщение',
};
export const problemStates: Record<ProblemState, string> = {
  ACTIVE: 'Активная', DEFERRED: 'Отложена', RESOLVED: 'Решена',
};
const formatter = new Intl.DateTimeFormat('ru-RU', {
  day: '2-digit', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit', second: '2-digit',
  timeZoneName: 'short',
});
export function dateTime(value: string | number | null) {
  if (value === null) return '—';
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? '—' : formatter.format(date);
}
export const timezone = Intl.DateTimeFormat().resolvedOptions().timeZone;
export function dateInputValue(date: Date) {
  return new Date(date.getTime() - date.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
}
export function age(at: string) {
  const minutes = Math.max(0, Math.floor((Date.now() - new Date(at).getTime()) / 60000));
  if (minutes < 1) return 'Менее минуты';
  if (minutes < 60) return minutes + ' мин';
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return hours + ' ч ' + (minutes % 60) + ' мин';
  return Math.floor(hours / 24) + ' дн ' + (hours % 24) + ' ч';
}

export function Status({ status }: { status: JobStatus }) {
  const Icon = { QUEUED: Clock3, ACCEPTED: Clock3, ISSUED: CheckCircle2, REJECTED: XCircle }[status];
  return <span className={'pill status-' + status.toLowerCase()}><Icon size={15} aria-hidden="true" />{statuses[status]}</span>;
}
export function ProblemBadge({ state }: { state: ProblemState }) {
  const Icon = { ACTIVE: AlertCircle, DEFERRED: Clock3, RESOLVED: CheckCircle2 }[state];
  return <span className={'pill state-' + state.toLowerCase()}><Icon size={15} aria-hidden="true" />{problemStates[state]}</span>;
}
export function Attention() {
  return <span className="attention"><AlertCircle size={15} aria-hidden="true" /> Требует внимания оператора</span>;
}
export function ErrorNotice({ message, children }: { message: string; children?: ReactNode }) {
  return <div className="notice error-notice" role="alert"><AlertCircle size={20} aria-hidden="true" /><div><p>{message}</p>{children}</div></div>;
}
export function Notice({ children, variant = 'info' }: { children: ReactNode; variant?: 'info' | 'success' | 'warning' }) {
  const Icon = variant === 'success' ? CheckCircle2 : variant === 'warning' ? AlertCircle : Circle;
  return <div className={'notice ' + variant} role="status"><Icon size={20} aria-hidden="true" /><div>{children}</div></div>;
}
export function Spinner({ label = 'Загружаем данные…' }: { label?: string }) {
  return <div className="loading" role="status"><LoaderCircle size={24} className="spin" aria-hidden="true" />{label}</div>;
}
export function Empty({ title, children }: { title: string; children?: ReactNode }) {
  return <div className="empty"><div className="empty-icon"><FileText size={25} aria-hidden="true" /></div><h3>{title}</h3>{children}</div>;
}
export function PageHeader({ title, description, children, back }: { title: string; description?: string; children?: ReactNode; back?: { to: string; label: string } }) {
  return <header className="page-head">
    <div>
      {back && <Link className="back-link" to={back.to}><ArrowLeft size={17} aria-hidden="true" />{back.label}</Link>}
      <h1>{title}</h1>{description && <p className="page-description">{description}</p>}
    </div>
    {children && <div className="head-actions">{children}</div>}
  </header>;
}
export function UpdateStatus({ updatedAt, refresh, loading }: { updatedAt: number | null; loading: boolean; refresh: () => void }) {
  return <div className="update-status">
    <span>{updatedAt ? 'Обновлено ' + new Date(updatedAt).toLocaleTimeString('ru-RU') : 'Автообновление'}</span>
    <button type="button" className="icon-button" onClick={refresh} aria-label="Обновить данные" title="Обновить данные">
      <RefreshCw size={17} className={loading ? 'spin' : ''} aria-hidden="true" />
    </button>
  </div>;
}
export function Pagination({ total, page, size, onPage }: { total: number; page: number; size: number; onPage: (page: number) => void }) {
  return <div className="pagination">
    <span>{total === 0 ? '0 записей' : `${Math.min(total, page * size + 1)}–${Math.min(total, (page + 1) * size)} из ${total}`}</span>
    <nav aria-label="Страницы результатов">
      <button type="button" className="icon-button" aria-label="Предыдущая страница" disabled={page === 0} onClick={() => onPage(page - 1)}><ChevronLeft size={20} aria-hidden="true" /></button>
      <span className="page-number">{page + 1} / {Math.max(1, Math.ceil(total / size))}</span>
      <button type="button" className="icon-button" aria-label="Следующая страница" disabled={(page + 1) * size >= total} onClick={() => onPage(page + 1)}><ChevronRight size={20} aria-hidden="true" /></button>
    </nav>
  </div>;
}
export function Details({ children }: { children: ReactNode }) { return <dl className="details">{children}</dl>; }
export function Detail({ label, children }: { label: string; children: ReactNode }) {
  return <div><dt>{label}</dt><dd>{children}</dd></div>;
}
export function JobFacts({ job, technical = false }: { job: Job; technical?: boolean }) {
  return <Details>
    <Detail label="Получатель">{job.recipient}</Detail>
    <Detail label="Тип сертификата">{job.type}</Detail>
    <Detail label={technical ? 'ID задания / операции' : 'ID задания'}><span className="identifier">{job.id}</span></Detail>
    <Detail label="Создано">{dateTime(job.createdAt)}</Detail>
    <Detail label="Изменено">{dateTime(job.updatedAt)}</Detail>
    {job.parentId && <Detail label="Исходное задание"><Link className="identifier" to={(technical ? '/ops/jobs/' : '/jobs/') + job.parentId}>{job.parentId}</Link></Detail>}
  </Details>;
}
export function CertificateResult({ job }: { job: Job }) {
  if (job.status === 'ISSUED' && job.certificate) return <section className="certificate-result" aria-label="Результат выдачи">
    <div className="result-icon"><ShieldCheck size={26} aria-hidden="true" /></div>
    <div><p className="result-label">Сертификат выдан</p><h2>{job.certificate.number}</h2><p>Дата выдачи {dateTime(job.certificate.issuedAt)}</p></div>
  </section>;
  if (job.status === 'REJECTED') return <Notice variant="warning"><strong>Внешняя система отказала в выдаче</strong><p>{job.rejection || 'Причина отказа отсутствует.'}</p></Notice>;
  return <Notice>{job.status === 'ACCEPTED' ? 'Принято внешней системой. Ожидаем подтверждение результата выдачи.' : 'Задание сохранено. Ожидаем подтверждение приёма внешней системой.'}</Notice>;
}
export function HistoryPanel({ history, technical = false }: { history: History[]; technical?: boolean }) {
  return <section className="panel">
    <div className="panel-heading"><h2>{technical ? 'Журнал обмена' : 'История задания'}</h2><span className="muted">{history.length} событий</span></div>
    {history.length === 0 ? <Empty title="Пока нет событий" /> : <ol className="timeline">
      {[...history].sort((a, b) => new Date(b.at).getTime() - new Date(a.at).getTime()).map((event, index) => <li key={event.at + event.action + index}>
        <div className="timeline-dot" /><div className="timeline-body">
          <div className="timeline-top"><strong>{event.message || event.action}</strong><time dateTime={event.at}>{dateTime(event.at)}</time></div>
          <p>{event.actor}{technical && ' · ' + event.action}</p>
          {technical && (event.attemptId || event.eventId) && <details className="event-ids"><summary>Идентификаторы</summary><Details>
            {event.attemptId && <Detail label="Попытка"><span className="identifier">{event.attemptId}</span></Detail>}
            {event.eventId && <Detail label="Событие"><span className="identifier">{event.eventId}</span></Detail>}
          </Details></details>}
        </div>
      </li>)}
    </ol>}
  </section>;
}
export function ProblemFacts({ problem }: { problem: Problem }) {
  return <Details>
    <Detail label="ID проблемы"><span className="identifier">{problem.id}</span></Detail>
    <Detail label="Тип проблемы">{problemKinds[problem.kind]}</Detail>
    <Detail label="Возраст">{age(problem.createdAt)}</Detail>
    <Detail label="Обнаружена">{dateTime(problem.createdAt)}</Detail>
    <Detail label="Изменена">{dateTime(problem.updatedAt)}</Detail>
    {problem.deferUntil && <Detail label="Отложена до">{dateTime(problem.deferUntil)}</Detail>}
    {problem.deferReason && <Detail label="Причина отложения">{problem.deferReason}</Detail>}
  </Details>;
}
