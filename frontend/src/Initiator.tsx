import { ArrowRight, FilePlus2, Link2 } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import type { FormEvent } from 'react';
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom';
import { ApiError, errorMessage } from './api';
import type { CreateIntent, Job, JobDetail } from './api';
import { clearIntent, createIntent, loadIntent, saveIntent, validateText } from './intent';
import { useSession } from './session';
import { useResource } from './useResource';
import { Attention, CertificateResult, ErrorNotice, HistoryPanel, JobFacts, Notice, PageHeader, Spinner, Status, UpdateStatus } from './ui';

export function InitiatorDetail() {
  const { id } = useParams();
  const resource = useResource<JobDetail>('/jobs/' + id);
  const data = resource.data;
  return <>
    <PageHeader title={data?.job.recipient || 'Карточка задания'} description={data?.job.type} back={{ to: '/jobs', label: 'Мои задания' }}>
      <UpdateStatus {...resource} />
      {data?.job.status === 'REJECTED' && <Link className="button primary" to={'/jobs/new?parent=' + data.job.id}><FilePlus2 size={18} aria-hidden="true" />Исправить и создать новое</Link>}
    </PageHeader>
    {resource.error && <ErrorNotice message={(data ? 'Показаны последние полученные данные. ' : '') + resource.error}><button className="button small" onClick={resource.refresh}>Повторить</button></ErrorNotice>}
    {!data && !resource.error && <Spinner />}
    {data && <>
      <div className="detail-grid">
        <section className="panel detail-panel">
          <div className="panel-heading"><h2>Задание</h2><Status status={data.job.status} /></div>
          <div className="panel-body">
            {data.job.needsAttention && <Attention />}
            <JobFacts job={data.job} />
            {data.childIds.length > 0 && <div className="related"><h3><Link2 size={17} aria-hidden="true" /> Связанные задания</h3>
              <ul>{data.childIds.map(child => <li key={child}><Link className="identifier" to={'/jobs/' + child}>{child}</Link></li>)}</ul>
            </div>}
          </div>
        </section>
        <section className="panel detail-panel">
          <div className="panel-heading"><h2>Результат выдачи</h2></div>
          <div className="panel-body result-body" aria-live="polite">
            <CertificateResult job={data.job} />
            {data.job.status === 'REJECTED' && <p className="muted">Исправьте данные в новом связанном задании. История этого задания сохранится.</p>}
          </div>
        </section>
      </div>
      <HistoryPanel history={data.history} />
    </>}
  </>;
}

export function NewJobPage() {
  const { session } = useSession();
  const [params] = useSearchParams();
  const parentId = params.get('parent');
  const stored = loadIntent(session.user.username);
  if (stored) return <CreationForm key={stored.requestId} recovered={stored} parentId={stored.parentId} />;
  return parentId ? <NewFromParent key={parentId} id={parentId} /> : <CreationForm key="new" parentId={null} />;
}

function NewFromParent({ id }: { id: string }) {
  const resource = useResource<JobDetail>('/jobs/' + id);
  if (!resource.data) return <>
    <PageHeader title="Новое связанное задание" back={{ to: '/jobs', label: 'Мои задания' }} />
    {resource.error ? <ErrorNotice message={resource.error}><button className="button" onClick={resource.refresh}>Повторить</button></ErrorNotice> : <Spinner />}
  </>;
  if (resource.data.job.status !== 'REJECTED') return <>
    <PageHeader title="Новое связанное задание" back={{ to: '/jobs/' + id, label: 'Исходное задание' }} />
    <ErrorNotice message="Новое связанное задание можно создать только после подтверждённого отказа." />
  </>;
  return <CreationForm parentId={id} parent={resource.data.job} />;
}

export function CreationForm({ recovered = null, parentId, parent }: {
  recovered?: CreateIntent | null; parentId: string | null; parent?: Job;
}) {
  const { request, session } = useSession();
  const navigate = useNavigate();
  const [recipient, setRecipient] = useState(recovered?.recipient ?? parent?.recipient ?? '');
  const [type, setType] = useState(recovered?.type ?? parent?.type ?? '');
  const [pending, setPending] = useState<CreateIntent | null>(recovered);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const lock = useRef(false);
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; };
  }, []);
  const username = session.user.username;
  const invalidValues = !validateText(recipient, 120) || !validateText(type, 64);
  const title = pending ? 'Восстановление создания' : parentId ? 'Новое связанное задание' : 'Новое задание';

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (lock.current) return;
    if (!pending && invalidValues) {
      setError('Заполните поля: получатель — до 120, тип — до 64 символов без управляющих символов.');
      return;
    }
    lock.current = true;
    setBusy(true);
    setError('');
    let intent: CreateIntent;
    try {
      // Persist the precise command before any network request.
      intent = pending || createIntent(recipient, type, parentId);
      saveIntent(username, intent);
      setPending(intent);
    } catch {
      setError('Не удалось сохранить намерение в этой вкладке. Запрос не отправлен.');
      setBusy(false);
      lock.current = false;
      return;
    }
    try {
      const job = await request<Job>('/jobs', { method: 'POST', body: intent, signal: AbortSignal.timeout(12000) });
      if (!job || typeof job.id !== 'string' || !job.id) throw new ApiError(0, 'Не удалось получить ID задания.');
      clearIntent(username, intent.requestId);
      if (mounted.current) navigate('/jobs/' + job.id, { replace: true });
    } catch (cause) {
      if (cause instanceof ApiError && [400, 403, 404, 409].includes(cause.status)) {
        clearIntent(username, intent.requestId);
        setPending(null);
        setError(errorMessage(cause));
      } else {
        setError('Подтверждение создания не получено. ' + errorMessage(cause) + ' Повторите то же намерение.');
      }
    } finally {
      setBusy(false);
      lock.current = false;
    }
  }

  return <>
    <PageHeader title={title} description={pending ? 'Получите ответ приложения по сохранённому намерению.' : 'Заполните данные для выдачи условного сертификата.'} back={{ to: '/jobs', label: 'Мои задания' }} />
    <div className="create-grid">
      <section className="panel detail-panel">
        <div className="panel-heading"><h2>Данные задания</h2><span className="muted">Обязательные поля</span></div>
        <form className="panel-body form-stack" onSubmit={submit}>
          {pending && <Notice variant="warning"><strong>Намерение сохранено</strong><p>При повторе приложение получит те же данные и идентификатор создания. Поля доступны только для чтения до получения однозначного ответа.</p></Notice>}
          {error && <ErrorNotice message={error} />}
          {parentId && <div className="related"><h3><Link2 size={17} aria-hidden="true" /> Исходное задание</h3><Link className="identifier" to={'/jobs/' + parentId}>{parentId}</Link>{parent?.rejection && <p className="muted">Причина отказа: {parent.rejection}</p>}</div>}
          <label>Получатель<input name="recipient" value={recipient} onChange={event => setRecipient(event.target.value)} readOnly={!!pending} required placeholder="Например, Учебная группа «Альфа»" /><span className="field-hint">Вымышленное обозначение, до 120 символов</span></label>
          <label>Тип сертификата<input name="type" list="certificate-types" value={type} onChange={event => setType(event.target.value)} readOnly={!!pending} required placeholder="Выберите или укажите свой тип" /><datalist id="certificate-types"><option value="Участие" /><option value="Обучение" /><option value="Достижение" /><option value="Архивный" /></datalist><span className="field-hint">До 64 символов. Можно ввести собственный тип.</span></label>
          {!pending && <div className="type-shortcuts" aria-label="Поддерживаемые типы">
            {['Участие', 'Обучение', 'Достижение'].map(value => <button type="button" className={'button small ' + (type === value ? 'selected-type' : '')} key={value} onClick={() => setType(value)}>{value}</button>)}
          </div>}
          <div className="form-actions">
            <button type="submit" className="button primary" disabled={busy}>{busy ? 'Отправляем…' : pending ? 'Повторить создание' : 'Создать задание'}<ArrowRight size={18} aria-hidden="true" /></button>
            <Link className="button" to="/jobs">{pending ? 'Вернуться к списку' : 'Отмена'}</Link>
          </div>
        </form>
      </section>
      <aside className="panel guide-panel" aria-label="Как происходит выдача">
        <FilePlus2 size={27} strokeWidth={1.7} aria-hidden="true" />
        <h2>Как происходит выдача</h2>
        <ol className="guide-steps"><li>Приложение сохраняет задание.</li><li>Внешняя система принимает его к обработке.</li><li>После подтверждения результат появится в карточке и, при выдаче, в отчёте.</li></ol>
        <div className="guide-tip"><strong>Для демонстрации отказа</strong><p>Укажите тип «Архивный». Внешняя система вернёт причину отказа — после этого можно создать исправленное задание.</p></div>
      </aside>
    </div>
  </>;
}
