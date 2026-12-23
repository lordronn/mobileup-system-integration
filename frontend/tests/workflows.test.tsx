// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { App } from '../src/App';
import type { CreateIntent, Exchange, Job, Problem, ProblemDetail, User } from '../src/api';
import { loadIntent } from '../src/intent';

const initiator: User = { username: 'user01', displayName: 'Тестовый инициатор', role: 'INITIATOR' };
const operator: User = { username: 'operator01', displayName: 'Тестовый оператор', role: 'OPERATOR' };
const id = 'a82a1e46-eee5-4771-9866-420e1d929d2b';
const problemId = 'be5ce10d-5260-4c76-8630-3daaddb63eaa';
const timestamp = '2026-12-23T17:24:36Z';
const baseJob: Job = {
  id, recipient: 'Учебная группа', type: 'Участие', status: 'QUEUED',
  createdAt: timestamp, updatedAt: timestamp, parentId: null,
  certificate: null, rejection: null, needsAttention: false,
};
const baseProblem: Problem = {
  id: problemId, jobId: id, kind: 'DELIVERY', state: 'ACTIVE',
  reason: 'Ошибка доставки', createdAt: timestamp, updatedAt: timestamp,
  version: 1, deferUntil: null, deferReason: null, canClose: false,
};
const sessionKey = 'certificates.session';
function json(value: unknown, status = 200) {
  return new Response(JSON.stringify(value), { status, headers: { 'Content-Type': 'application/json' } });
}
function boot(user: User, path: string, handler: (path: string, init: RequestInit) => Promise<Response> | Response) {
  sessionStorage.setItem(sessionKey, 'session-token');
  window.history.replaceState({}, '', path);
  vi.stubGlobal('fetch', vi.fn(async (input: string, init: RequestInit) => {
    const endpoint = new URL(input, window.location.origin);
    if (endpoint.pathname === '/api/session') return json(user);
    return handler(endpoint.pathname + endpoint.search, init);
  }));
  return render(<App />);
}
const jobDetail = (job: Job) => ({ job, childIds: [], history: [] });

beforeEach(() => {
  window.scrollTo = vi.fn();
  sessionStorage.clear();
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});
describe('initiator', () => {
  it('recovers lost creation response across reload, reuses the same body and clears only after acceptance', async () => {
    const requests: CreateIntent[] = [];
    const handler = async (path: string, init: RequestInit) => {
      if (path === '/api/jobs' && init.method === 'POST') {
        const body = JSON.parse(String(init.body)) as CreateIntent;
        requests.push(body);
        expect(loadIntent(initiator.username)).toEqual(body);
        if (requests.length === 1) throw new TypeError('lost response');
        return json(baseJob, 200);
      }
      if (path === '/api/jobs/' + id) return json(jobDetail(baseJob));
      throw new Error(path);
    };
    const first = boot(initiator, '/jobs/new', handler);
    fireEvent.change(await screen.findByLabelText('Получатель', { exact: false }), { target: { value: ' Учебная группа ' } });
    fireEvent.change(screen.getByLabelText('Тип сертификата', { exact: false }), { target: { value: 'Участие' } });
    fireEvent.click(screen.getByRole('button', { name: 'Создать задание' }));
    await screen.findByText(/Подтверждение создания не получено/);
    expect(requests[0].recipient).toBe('Учебная группа');
    expect(loadIntent('user02')).toBeNull();
    first.unmount();
    boot(initiator, '/jobs/new', handler);
    const recipient = await screen.findByLabelText('Получатель', { exact: false });
    expect(recipient).toHaveAttribute('readonly');
    expect(recipient).toHaveValue('Учебная группа');
    fireEvent.click(screen.getByRole('button', { name: 'Повторить создание' }));
    await screen.findByText('Принято приложением', { exact: true });
    expect(requests[1]).toEqual(requests[0]);
    expect(loadIntent(initiator.username)).toBeNull();
    expect(screen.queryByText('Выполнено', { exact: true })).toBeNull();
    expect(screen.queryByRole('link', { name: /Исправить и создать новое/ })).toBeNull();
  });

  it('keeps an uncertain intent after session expiry and hides it for another login', async () => {
    const first = boot(initiator, '/jobs/new', (path, init) => {
      if (path === '/api/jobs' && init.method === 'POST') return json({ code: 'UNAUTHORIZED', message: 'Сеанс истёк' }, 401);
      throw new Error(path);
    });
    fireEvent.change(await screen.findByLabelText('Получатель', { exact: false }), { target: { value: 'Учебная группа' } });
    fireEvent.change(screen.getByLabelText('Тип сертификата', { exact: false }), { target: { value: 'Обучение' } });
    fireEvent.click(screen.getByRole('button', { name: 'Создать задание' }));
    await screen.findByRole('heading', { name: 'Вход в систему' });
    expect(loadIntent('user01')).toMatchObject({ recipient: 'Учебная группа', type: 'Обучение' });
    expect(sessionStorage.getItem(sessionKey)).toBeNull();
    first.unmount();
    boot({ ...initiator, username: 'user02' }, '/jobs/new', path => { throw new Error(path); });
    expect(await screen.findByLabelText('Получатель', { exact: false })).toHaveValue('');
    expect(screen.queryByText('Намерение сохранено')).toBeNull();
    expect(loadIntent('user01')).not.toBeNull();
  });

  it('ignores an older list response arriving after a filter change', async () => {
    let release: (response: Response) => void = () => {};
    let originalStarted = false;
    const issued: Job = { ...baseJob, status: 'ISSUED', recipient: 'Выданное задание', certificate: { number: 'CERT-88', issuedAt: timestamp } };
    boot(initiator, '/jobs', path => {
      if (path.startsWith('/api/jobs?') && path.includes('status=ISSUED')) return json({ items: [issued], total: 1, page: 0, size: 20 });
      if (path.startsWith('/api/jobs?')) {
        originalStarted = true;
        return new Promise<Response>(resolve => { release = resolve; });
      }
      throw new Error(path);
    });
    await waitFor(() => expect(originalStarted).toBe(true));
    fireEvent.change(screen.getByLabelText('Фильтр по статусу'), { target: { value: 'ISSUED' } });
    await screen.findByText('Выданное задание');
    await act(async () => { release(json({ items: [baseJob], total: 1, page: 0, size: 20 })); });
    expect(screen.getByText('Выданное задание')).toBeInTheDocument();
    expect(screen.queryByText(baseJob.recipient)).toBeNull();
  });

  it('allows a correction only for confirmed rejection and sends a new linked intent', async () => {
    const parent = { ...baseJob, status: 'REJECTED' as const, type: 'Архивный', rejection: 'Тип не поддерживается' };
    const childId = 'a82a1e46-eee5-4771-9866-420e1d929d2c';
    let submitted: CreateIntent | undefined;
    boot(initiator, '/jobs/' + id, (path, init) => {
      if (path === '/api/jobs/' + id) return json(jobDetail(parent));
      if (path === '/api/jobs' && init.method === 'POST') {
        submitted = JSON.parse(String(init.body));
        return json({ ...baseJob, parentId: id, id: childId }, 201);
      }
      if (path === '/api/jobs/' + childId) return json(jobDetail({ ...baseJob, parentId: id, id: childId }));
      throw new Error(path);
    });
    await screen.findByText('Тип не поддерживается');
    fireEvent.click(screen.getByRole('link', { name: 'Исправить и создать новое' }));
    expect(await screen.findByLabelText('Получатель', { exact: false })).toHaveValue(parent.recipient);
    expect(screen.getByLabelText('Тип сертификата', { exact: false })).toHaveValue('Архивный');
    fireEvent.click(screen.getByRole('button', { name: 'Обучение' }));
    fireEvent.click(screen.getByRole('button', { name: 'Создать задание' }));
    await screen.findByText('Принято приложением', { exact: true });
    expect(submitted).toMatchObject({ parentId: id, recipient: parent.recipient, type: 'Обучение' });
    expect(submitted?.requestId).toMatch(/^[a-f0-9-]{36}$/i);
  });

  it('renders a confirmed certificate and uses the separate server report', async () => {
    const issued: Job = { ...baseJob, status: 'ISSUED', certificate: { number: 'CERT-777', issuedAt: timestamp } };
    const read: string[] = [];
    boot(initiator, '/jobs/' + id, path => {
      read.push(path);
      if (path === '/api/jobs/' + id) return json(jobDetail(issued));
      if (path.startsWith('/api/report?')) return json({ items: [issued], page: 0, size: 20, total: 1 });
      throw new Error(path);
    });
    await screen.findByText('CERT-777');
    expect(screen.getByRole('region', { name: 'Результат выдачи' })).toHaveTextContent('Дата выдачи');
    fireEvent.click(screen.getByRole('link', { name: 'Отчёт о выдаче' }));
    await screen.findByText('CERT-777');
    expect(read.some(path => path.startsWith('/api/report?'))).toBe(true);
    expect(screen.queryByRole('link', { name: 'Очередь проблем' })).toBeNull();
  });
});

describe('operator', () => {
  it('retains the defer form on refreshed problem versions and requires an explicit version review', async () => {
    let current = { ...baseProblem };
    let submitted: unknown;
    const exchange: Exchange = {
      job: baseJob, external: null, externalObservedAt: null, checkedAt: timestamp,
      checkOutcome: 'UNKNOWN', nextAttemptAt: null, canRetry: true, canReconcile: true,
      problems: [current], history: [],
    };
    boot(operator, '/ops/problems/' + problemId, (path, init) => {
      if (path === '/api/ops/problems/' + problemId) {
        const detail: ProblemDetail = { problem: current, exchange, history: [] };
        return json(detail);
      }
      if (path.endsWith('/defer') && init.method === 'POST') {
        submitted = JSON.parse(String(init.body));
        current = { ...current, state: 'DEFERRED', version: 3, deferUntil: new Date(Date.now() + 3600000).toISOString() };
        return json(current);
      }
      throw new Error(path);
    });
    await screen.findByText(/Исход неизвестен/);
    fireEvent.click(screen.getByRole('button', { name: 'Отложить разбор' }));
    const field = screen.getByLabelText('Причина отложения', { exact: false });
    fireEvent.change(field, { target: { value: 'Ожидается проверка' } });
    current = { ...current, version: 2 };
    fireEvent.click(screen.getByRole('button', { name: 'Обновить данные' }));
    await screen.findByText(/Проблема обновилась/);
    expect(field).toHaveValue('Ожидается проверка');
    expect(screen.getByRole('button', { name: 'Подтвердить отложение' })).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: 'Использовать актуальную версию' }));
    fireEvent.click(screen.getByRole('button', { name: 'Подтвердить отложение' }));
    await screen.findByText(/Разбор отложен до/);
    expect(submitted).toMatchObject({ version: 2, reason: 'Ожидается проверка' });
    await waitFor(() => expect(screen.getByText('Отложена', { exact: true })).toBeInTheDocument());
    expect(screen.queryByRole('link', { name: 'Новое задание' })).toBeNull();
  });

  it('closes only a closable inbound incident and sends a mandatory comment', async () => {
    let current: Problem = { ...baseProblem, jobId: null, kind: 'INBOUND', canClose: true };
    let submitted: unknown;
    boot(operator, '/ops/problems/' + problemId, (path, init) => {
      if (path === '/api/ops/problems/' + problemId) return json({ problem: current, exchange: null, history: [] });
      if (path.endsWith('/close') && init.method === 'POST') {
        submitted = JSON.parse(String(init.body));
        current = { ...current, state: 'RESOLVED', canClose: false, version: 2 };
        return json(current);
      }
      throw new Error(path);
    });
    await screen.findByText('Входящее сообщение', { selector: 'h1' });
    fireEvent.click(screen.getByRole('button', { name: 'Завершить разбор' }));
    const field = screen.getByLabelText('Комментарий', { exact: false });
    fireEvent.change(field, { target: { value: '   ' } });
    fireEvent.click(screen.getByRole('button', { name: 'Подтвердить завершение' }));
    await screen.findByText(/Укажите причину или комментарий/);
    expect(submitted).toBeUndefined();
    fireEvent.change(field, { target: { value: 'Разбор сообщения выполнен' } });
    fireEvent.click(screen.getByRole('button', { name: 'Подтвердить завершение' }));
    await screen.findByText('Разбор входящего инцидента завершён.');
    expect(submitted).toEqual({ version: 1, comment: 'Разбор сообщения выполнен' });
    await waitFor(() => expect(screen.getByText('Решена', { exact: true })).toBeInTheDocument());
    expect(within(screen.getByRole('main')).queryByText('Выполнено')).toBeNull();
  });
});
