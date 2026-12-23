import { Clock3, RefreshCw, Repeat2, SearchCheck, ShieldCheck } from 'lucide-react';
import { useRef, useState } from 'react';
import type { FormEvent } from 'react';
import { Link, useParams } from 'react-router-dom';
import { ApiError, errorMessage } from './api';
import type { Exchange, Problem, ProblemDetail } from './api';
import { useSession } from './session';
import { useResource } from './useResource';
import { Attention, CertificateResult, Detail, Details, Empty, ErrorNotice, HistoryPanel, JobFacts, Notice, PageHeader, ProblemBadge, ProblemFacts, Spinner, Status, UpdateStatus, dateInputValue, dateTime, problemKinds, timezone } from './ui';

const outcomes = { FOUND: 'Операция обнаружена', NOT_FOUND: 'Подтверждённое отсутствие операции', UNKNOWN: 'Исход неизвестен (проверка не подтвердила состояние)' };

function ExchangeActions({ exchange, refresh }: { exchange: Exchange; refresh: () => void }) {
  const { request } = useSession();
  const [busy, setBusy] = useState<'retry' | 'reconcile' | null>(null);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const lock = useRef(false);
  async function command(action: 'retry' | 'reconcile') {
    if (lock.current) return;
    lock.current = true; setBusy(action); setError(''); setNotice('');
    try {
      await request<{ jobId: string }>('/ops/jobs/' + exchange.job.id + '/' + action, { method: 'POST', body: {}, signal: AbortSignal.timeout(12000) });
      setNotice(action === 'retry' ? 'Команда повторной доставки принята приложением.' : 'Команда сверки принята приложением.');
    } catch (cause) {
      const uncertain = !(cause instanceof ApiError) || cause.status === 0 || cause.status >= 500;
      setError((uncertain ? 'Подтверждение команды не получено. Проверьте обновлённое состояние. ' : '') + errorMessage(cause));
    } finally {
      refresh(); setBusy(null); lock.current = false;
    }
  }
  return <section className="panel action-panel">
    <div className="panel-heading"><h2>Действия оператора</h2></div>
    <div className="panel-body form-stack">
      <div className="action-option"><div><strong>Повтор доставки</strong><p>Повторно отправить ту же операцию по заданию.</p></div><button className="button" type="button" disabled={!!busy || !exchange.canRetry} onClick={() => void command('retry')}><Repeat2 size={17} aria-hidden="true" />{busy === 'retry' ? 'Отправляем…' : 'Повторить'}</button></div>
      <div className="action-option"><div><strong>Сверка</strong><p>Запросить состояние операции во внешней системе.</p></div><button className="button primary" type="button" disabled={!!busy || !exchange.canReconcile} onClick={() => void command('reconcile')}><RefreshCw size={17} aria-hidden="true" />{busy === 'reconcile' ? 'Отправляем…' : 'Запросить сверку'}</button></div>
      {notice && <Notice variant="success">{notice} Результат обмена появится после подтверждения.</Notice>}
      {error && <ErrorNotice message={error} />}
    </div>
  </section>;
}

function ExchangeFacts({ exchange }: { exchange: Exchange }) {
  const external = exchange.external;
  const checkOutcome = exchange.checkOutcome;
  return <div className="detail-grid">
    <section className="panel detail-panel">
      <div className="panel-heading"><h2>Задание</h2><Status status={exchange.job.status} /></div>
      <div className="panel-body result-body">
        {exchange.job.needsAttention && <Attention />}
        <JobFacts job={exchange.job} technical />
        <CertificateResult job={exchange.job} />
      </div>
    </section>
    <section className="panel detail-panel">
      <div className="panel-heading"><h2>Внешняя система</h2><SearchCheck size={21} aria-hidden="true" /></div>
      <div className="panel-body">
        <Details>
          <Detail label="Последнее подтверждённое состояние">{external ? <Status status={external.status} /> : 'Нет подтверждённого состояния'}</Detail>
          <Detail label="Время наблюдения">{dateTime(exchange.externalObservedAt)}</Detail>
          {external && <Detail label="Версия состояния">{external.version}</Detail>}
          {external?.certificate && <><Detail label="Внешний номер сертификата">{external.certificate.number}</Detail><Detail label="Время выдачи">{dateTime(external.certificate.issuedAt)}</Detail></>}
          {external?.rejection && <Detail label="Внешний отказ">{external.rejection}</Detail>}
          <Detail label="Последняя сверка">{dateTime(exchange.checkedAt)}</Detail>
          <Detail label="Результат сверки">{checkOutcome ? outcomes[checkOutcome] : 'Сверка ещё не выполнена'}</Detail>
          <Detail label="Следующая попытка">{exchange.nextAttemptAt ? dateTime(exchange.nextAttemptAt) : 'Не запланирована'}</Detail>
        </Details>
      </div>
    </section>
  </div>;
}

function RelatedProblems({ problems }: { problems: Problem[] }) {
  return <section className="panel">
    <div className="panel-heading"><h2>Проблемы обмена</h2><span className="muted">{problems.length} записей</span></div>
    {problems.length === 0 ? <Empty title="Проблемы обмена отсутствуют" /> : <div className="related-problems">{problems.map(problem => <article key={problem.id}>
      <div><Link className="row-title" to={'/ops/problems/' + problem.id}>{problemKinds[problem.kind]}</Link><p>{problem.reason}</p></div><ProblemBadge state={problem.state} />
    </article>)}</div>}
  </section>;
}

export function OperatorJob() {
  const { id } = useParams();
  const resource = useResource<Exchange>('/ops/jobs/' + id);
  const data = resource.data;
  return <>
    <PageHeader title={data?.job.recipient || 'Карточка обмена'} description={data?.job.type} back={{ to: '/ops/jobs', label: 'Задания' }}><UpdateStatus {...resource} /></PageHeader>
    {resource.error && <ErrorNotice message={(data ? 'Показаны последние полученные данные. ' : '') + resource.error}><button className="button small" onClick={resource.refresh}>Повторить</button></ErrorNotice>}
    {!data && !resource.error && <Spinner />}
    {data && <>
      <ExchangeFacts exchange={data} />
      <ExchangeActions key={data.job.id} exchange={data} refresh={resource.refresh} />
      <RelatedProblems problems={data.problems} />
      <HistoryPanel history={data.history} technical />
    </>}
  </>;
}

function ProblemActions({ problem, refresh }: { problem: Problem; refresh: () => void }) {
  const { request } = useSession();
  const [mode, setMode] = useState<'defer' | 'close' | null>(null);
  const [reason, setReason] = useState('');
  const [until, setUntil] = useState(() => dateInputValue(new Date(Date.now() + 3600000)));
  const [version, setVersion] = useState(problem.version);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [acceptedVersion, setAcceptedVersion] = useState(0);
  const lock = useRef(false);
  const waiting = problem.version < acceptedVersion;
  const changed = version !== problem.version;
  const allowed = mode === 'defer' ? problem.state === 'ACTIVE' : problem.canClose;
  function open(action: 'defer' | 'close') {
    setMode(action); setVersion(problem.version); setError(''); setNotice(''); setReason('');
  }
  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!mode || lock.current || !allowed || changed) return;
    if (!reason.trim() || [...reason.trim()].length > 1000) {
      setError('Укажите причину или комментарий длиной до 1000 символов.');
      return;
    }
    const deadline = new Date(until);
    if (mode === 'defer' && (!until || Number.isNaN(deadline.getTime()) || deadline <= new Date())) {
      setError('Укажите срок отложения в будущем.');
      return;
    }
    lock.current = true; setBusy(true); setError(''); setNotice('');
    try {
      const body = mode === 'defer' ? { version, reason: reason.trim(), until: deadline.toISOString() } : { version, comment: reason.trim() };
      const result = await request<Problem>('/ops/problems/' + problem.id + '/' + mode, { method: 'POST', body, signal: AbortSignal.timeout(12000) });
      setAcceptedVersion(result.version);
      setNotice(mode === 'defer' ? 'Разбор отложен до ' + dateTime(result.deferUntil) + '. Обмен продолжается.' : 'Разбор входящего инцидента завершён.');
      setMode(null); setReason('');
    } catch (cause) {
      const uncertain = !(cause instanceof ApiError) || cause.status === 0 || cause.status >= 500;
      setError((uncertain ? 'Ответ не подтверждён. Проверьте обновлённое состояние. ' : '') + errorMessage(cause));
    } finally {
      refresh(); setBusy(false); lock.current = false;
    }
  }
  return <section className="panel action-panel">
    <div className="panel-heading"><h2>Разбор проблемы</h2></div>
    <div className="panel-body form-stack">
      {notice && <Notice variant="success">{notice}</Notice>}
      {error && <ErrorNotice message={error} />}
      {!mode && <div className="form-actions">
        {problem.state === 'ACTIVE' && <button className="button" disabled={waiting} onClick={() => open('defer')}><Clock3 size={17} aria-hidden="true" />Отложить разбор</button>}
        {problem.canClose && <button className="button primary" disabled={waiting} onClick={() => open('close')}><ShieldCheck size={18} aria-hidden="true" />Завершить разбор</button>}
        {problem.state !== 'ACTIVE' && !problem.canClose && <p className="muted">Для текущего состояния действий по разбору нет.</p>}
      </div>}
      {mode && <form className="form-stack" onSubmit={submit}>
        <h3>{mode === 'defer' ? 'Отложить разбор' : 'Завершить разбор инцидента'}</h3>
        <p className="muted">{mode === 'defer' ? 'Проблема вернётся в активную очередь после указанного срока, если останется нерешённой. Автоматический обмен продолжается.' : 'Разбор входящего инцидента завершится с сохранением истории. Задания и результаты выдачи сохранят свои состояния.'}</p>
        {(!allowed || changed) && <Notice variant="warning">{!allowed ? 'Состояние изменилось. Это действие сейчас недоступно. Введённые значения сохранены.' : 'Проблема обновилась. Сверьте новые данные перед подтверждением.'}</Notice>}
        {changed && allowed && <button type="button" className="button" onClick={() => { setVersion(problem.version); setError(''); }}>Использовать актуальную версию</button>}
        <label>{mode === 'defer' ? 'Причина отложения' : 'Комментарий'}<textarea rows={4} required value={reason} maxLength={2000} onChange={e => setReason(e.target.value)} placeholder={mode === 'defer' ? 'Укажите причину отложения' : 'Опишите результат разбора'} /><span className="field-hint">До 1000 символов</span></label>
        {mode === 'defer' && <label>Отложить до<input type="datetime-local" required value={until} onChange={e => setUntil(e.target.value)} /><span className="field-hint">{timezone}</span></label>}
        <div className="form-actions"><button className="button primary" disabled={busy || changed || !allowed} type="submit">{busy ? 'Сохраняем…' : mode === 'defer' ? 'Подтвердить отложение' : 'Подтвердить завершение'}</button><button type="button" disabled={busy} className="button" onClick={() => { setMode(null); setError(''); }}>Отмена</button></div>
      </form>}
    </div>
  </section>;
}

export function OperatorProblem() {
  const { id } = useParams();
  const resource = useResource<ProblemDetail>('/ops/problems/' + id);
  const data = resource.data;
  return <>
    <PageHeader title={data ? problemKinds[data.problem.kind] : 'Карточка проблемы'} description={data ? data.problem.reason : undefined} back={{ to: '/ops/problems', label: 'Очередь проблем' }}><UpdateStatus {...resource} /></PageHeader>
    {resource.error && <ErrorNotice message={(data ? 'Показаны последние полученные данные. ' : '') + resource.error}><button className="button small" onClick={resource.refresh}>Повторить</button></ErrorNotice>}
    {!data && !resource.error && <Spinner />}
    {data && <>
      <div className="detail-grid">
        <section className="panel detail-panel">
          <div className="panel-heading"><h2>Сведения о проблеме</h2><ProblemBadge state={data.problem.state} /></div>
          <div className="panel-body">
            <ProblemFacts problem={data.problem} />
            {data.problem.jobId && <Link className="button" to={'/ops/jobs/' + data.problem.jobId}>Карточка обмена</Link>}
          </div>
        </section>
        <ProblemActions key={data.problem.id} problem={data.problem} refresh={resource.refresh} />
      </div>
      {data.exchange ? <>
        <ExchangeFacts exchange={data.exchange} />
        <ExchangeActions key={data.exchange.job.id} exchange={data.exchange} refresh={resource.refresh} />
        <HistoryPanel history={data.exchange.history} technical />
      </> : <Notice>Входящее сообщение не удалось связать с заданием. Разбор этого инцидента не меняет реестр заданий и результаты выдачи.</Notice>}
      <HistoryPanel history={data.history} technical />
    </>}
  </>;
}
