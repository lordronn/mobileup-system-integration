import { ArrowUpRight, Plus, Search } from 'lucide-react';
import { useEffect, useState } from 'react';
import type { FormEvent } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { query } from './api';
import type { Job, Page, Problem, ProblemState } from './api';
import { loadIntent } from './intent';
import { useSession } from './session';
import { useResource } from './useResource';
import { Attention, Empty, ErrorNotice, Pagination, PageHeader, ProblemBadge, Spinner, Status, UpdateStatus, age, dateTime, problemKinds, statuses, timezone } from './ui';

const PAGE_SIZE = 20;

function usePageParams() {
  const [params, setParams] = useSearchParams();
  const page = Math.max(0, Number(params.get('page')) || 0);
  function update(next: Record<string, string | number>) {
    const result = new URLSearchParams(params);
    result.delete('page');
    for (const [key, value] of Object.entries(next)) {
      if (String(value)) result.set(key, String(value));
      else result.delete(key);
    }
    setParams(result);
  }
  return { params, page, update };
}

function SearchField({ initial, onSearch }: { initial: string; onSearch: (q: string) => void }) {
  const [value, setValue] = useState(initial);
  useEffect(() => setValue(initial), [initial]);
  function submit(event: FormEvent) {
    event.preventDefault();
    onSearch(value.trim());
  }
  return <form className="search-field" onSubmit={submit}>
    <label className="search-input"><Search size={18} aria-hidden="true" /><input aria-label="Поиск по ID задания или номеру сертификата" placeholder="ID или № сертификата" value={value} onChange={e => setValue(e.target.value)} /></label>
    <button className="button" type="submit">Найти</button>
  </form>;
}

function ReportDates({ from, to, onApply }: { from: string; to: string; onApply: (values: Record<string, string>) => void }) {
  const [start, setStart] = useState(from);
  const [end, setEnd] = useState(to);
  const [error, setError] = useState('');
  useEffect(() => { setStart(from); setEnd(to); }, [from, to]);
  function submit(event: FormEvent) {
    event.preventDefault();
    if (start && end && new Date(start) >= new Date(end)) {
      setError('Конец периода должен быть позже начала.');
      return;
    }
    setError('');
    onApply({ from: start, to: end });
  }
  return <form className="date-form" onSubmit={submit}>
    <div className="date-fields">
      <label>Выдан с<input type="datetime-local" value={start} onChange={e => setStart(e.target.value)} /></label>
      <label>Выдан до (не включая)<input type="datetime-local" value={end} onChange={e => setEnd(e.target.value)} /></label>
      <button className="button" type="submit">Применить</button>
    </div>
    <p className="field-hint">Часовой пояс {timezone}</p>
    {error && <ErrorNotice message={error} />}
  </form>;
}

function iso(value: string | null) {
  if (!value) return undefined;
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? undefined : date.toISOString();
}

export function JobsList({ operator = false, report = false }: { operator?: boolean; report?: boolean }) {
  const { session } = useSession();
  const { params, page, update } = usePageParams();
  const q = params.get('q') || '';
  const status = params.get('status') || '';
  const from = params.get('from') || '';
  const to = params.get('to') || '';
  const endpoint = report ? '/report' : operator ? '/ops/jobs' : '/jobs';
  const resource = useResource<Page<Job>>(query(endpoint, {
    q, page, size: PAGE_SIZE, status: report ? undefined : status,
    from: report ? iso(from) : undefined, to: report ? iso(to) : undefined,
  }));
  const pending = !operator && loadIntent(session.user.username);
  const title = report ? 'Отчёт о выдаче' : operator ? 'Задания' : 'Мои задания';
  const description = report ? 'Сертификаты с подтверждённым результатом выдачи.' : operator ? 'Все задания для контроля состояния и сверки обмена.' : 'Следите за обработкой заданий и результатом выдачи сертификатов.';
  const prefix = operator ? '/ops/jobs/' : '/jobs/';
  const data = resource.data;
  const lastPage = data && Math.max(0, Math.ceil(data.total / PAGE_SIZE) - 1);
  useEffect(() => {
    if (lastPage !== null && page > lastPage) update({ page: lastPage });
  }, [lastPage, page, update]);

  return <>
    <PageHeader title={title} description={description}>
      {!operator && !report && <Link className="button primary" to="/jobs/new"><Plus size={19} aria-hidden="true" />{pending ? 'Восстановить создание' : 'Новое задание'}</Link>}
    </PageHeader>
    <section className="panel registry">
      <div className="panel-heading"><div><h2>{report ? 'Выданные сертификаты' : 'Реестр заданий'}</h2><span className="muted">{data ? 'Всего: ' + data.total : 'Список заданий'}</span></div><UpdateStatus {...resource} /></div>
      <div className="filters">
        <div className="filter-row">
          <SearchField initial={q} onSearch={value => update({ q: value })} />
          {!report && <label className="status-filter"><span className="sr-only">Фильтр по статусу</span><select value={status} onChange={e => update({ status: e.target.value })}>
            <option value="">Все статусы</option>{Object.entries(statuses).map(([code, label]) => <option key={code} value={code}>{label}</option>)}
          </select></label>}
          {(q || status || from || to) && <button type="button" className="button text-button" onClick={() => update({ q: '', status: '', from: '', to: '' })}>Сбросить</button>}
        </div>
        {report && <ReportDates from={from} to={to} onApply={update} />}
      </div>
      {resource.error && <ErrorNotice message={(data ? 'Показаны последние полученные данные. ' : '') + resource.error}><button className="button small" onClick={resource.refresh}>Повторить</button></ErrorNotice>}
      {!data && !resource.error && <Spinner />}
      {data && (data.items.length === 0 ? <Empty title={report ? 'Нет выданных сертификатов' : 'Задания не найдены'}>
        <p>{q || status || from || to ? 'Попробуйте изменить условия поиска.' : report ? 'Здесь появятся выполненные задания.' : 'Здесь будут отображаться задания после сохранения.'}</p>
        {!operator && !report && !q && !status && <Link className="button primary" to="/jobs/new">Создать задание</Link>}
      </Empty> : <table className="data-table">
        <thead><tr><th scope="col">Получатель / тип</th>{!report && <th scope="col">Статус</th>}<th scope="col">Сертификат</th><th scope="col">{report ? 'Дата выдачи' : 'Дата создания'}</th><th scope="col"><span className="sr-only">Открыть</span></th></tr></thead>
        <tbody>{data.items.map(job => <tr key={job.id}>
          <td data-label="Получатель / тип"><Link className="row-title" to={prefix + job.id}>{job.recipient}</Link><span className="row-subtitle">{job.type}</span><span className="row-id">{job.id}</span></td>
          {!report && <td data-label="Статус"><Status status={job.status} />{job.status === 'ACCEPTED' && <span className="row-subtitle">Ожидаем результат</span>}{job.needsAttention && <Attention />}</td>}
          <td data-label="Сертификат">{job.status === 'ISSUED' && job.certificate ? <span className="certificate-number">{job.certificate.number}</span> : <span className="muted">—</span>}</td>
          <td data-label={report ? 'Дата выдачи' : 'Дата создания'} className="date-cell">{dateTime(report ? job.certificate?.issuedAt || null : job.createdAt)}</td>
          <td className="row-action"><Link className="icon-button" aria-label={'Открыть задание ' + job.recipient + ' ' + job.id} to={prefix + job.id}><ArrowUpRight size={18} aria-hidden="true" /></Link></td>
        </tr>)}</tbody>
      </table>)}
      {data && <Pagination total={data.total} page={page} size={PAGE_SIZE} onPage={value => update({ page: value })} />}
    </section>
  </>;
}

const tabs: { state: ProblemState; label: string }[] = [
  { state: 'ACTIVE', label: 'Активные' }, { state: 'DEFERRED', label: 'Отложенные' }, { state: 'RESOLVED', label: 'Решённые' },
];

export function ProblemsList() {
  const { params, page, update } = usePageParams();
  const q = params.get('q') || '';
  const state = tabs.some(tab => tab.state === params.get('state')) ? params.get('state')! : 'ACTIVE';
  const resource = useResource<Page<Problem>>(query('/ops/problems', { state, q, page, size: PAGE_SIZE }));
  const data = resource.data;
  const lastPage = data && Math.max(0, Math.ceil(data.total / PAGE_SIZE) - 1);
  useEffect(() => {
    if (lastPage !== null && page > lastPage) update({ page: lastPage });
  }, [lastPage, page, update]);
  return <>
    <PageHeader title="Очередь проблем" description="Контролируйте сбои и восстанавливайте обмен по заданиям." />
    <section className="panel registry">
      <div className="panel-heading"><h2>Проблемы обмена</h2><UpdateStatus {...resource} /></div>
      <nav className="tabs" aria-label="Состояние разбора">{tabs.map(tab => <button key={tab.state} type="button" aria-pressed={state === tab.state} className={state === tab.state ? 'selected' : ''} onClick={() => update({ state: tab.state })}>{tab.label}{state === tab.state && data && <span className="tab-count">{data.total}</span>}</button>)}</nav>
      <div className="filters filter-row"><SearchField initial={q} onSearch={value => update({ q: value })} />{q && <button className="button text-button" onClick={() => update({ q: '' })}>Сбросить</button>}</div>
      {resource.error && <ErrorNotice message={(data ? 'Показаны последние полученные данные. ' : '') + resource.error}><button className="button small" onClick={resource.refresh}>Повторить</button></ErrorNotice>}
      {!data && !resource.error && <Spinner />}
      {data && (data.items.length === 0 ? <Empty title={q ? 'Проблемы не найдены' : state === 'ACTIVE' ? 'Нет активных проблем' : state === 'DEFERRED' ? 'Нет отложенных проблем' : 'Нет решённых проблем'}>
        <p>{q ? 'Попробуйте другой ID или номер сертификата.' : state === 'ACTIVE' ? 'Новые проблемы появятся здесь автоматически.' : 'Здесь будут отображаться проблемы в выбранном состоянии.'}</p>
      </Empty> : <table className="data-table problem-table">
        <thead><tr><th scope="col">Проблема</th><th scope="col">Состояние</th><th scope="col">Возраст</th><th scope="col">Обновлено</th><th scope="col"><span className="sr-only">Открыть</span></th></tr></thead>
        <tbody>{data.items.map(problem => <tr key={problem.id}>
          <td data-label="Проблема"><Link className="row-title" to={'/ops/problems/' + problem.id}>{problemKinds[problem.kind]}</Link><span className="row-subtitle">{problem.reason}</span><span className="row-id">{problem.jobId ? 'Задание ' + problem.jobId : 'Инцидент ' + problem.id}</span></td>
          <td data-label="Состояние"><ProblemBadge state={problem.state} />{problem.deferUntil && problem.state === 'DEFERRED' && <span className="row-subtitle">До {dateTime(problem.deferUntil)}</span>}</td>
          <td data-label="Возраст">{age(problem.createdAt)}</td><td data-label="Обновлено" className="date-cell">{dateTime(problem.updatedAt)}</td>
          <td className="row-action"><Link className="icon-button" aria-label={'Открыть проблему ' + problem.id} to={'/ops/problems/' + problem.id}><ArrowUpRight size={18} aria-hidden="true" /></Link></td>
        </tr>)}</tbody>
      </table>)}
      {data && <Pagination total={data.total} page={page} size={PAGE_SIZE} onPage={value => update({ page: value })} />}
    </section>
  </>;
}
