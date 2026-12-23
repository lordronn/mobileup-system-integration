export type User = { username: string; displayName: string; role: 'INITIATOR' | 'OPERATOR' };
export type JobStatus = 'QUEUED' | 'ACCEPTED' | 'ISSUED' | 'REJECTED';
export type Certificate = { number: string; issuedAt: string };
export type Job = {
  id: string;
  recipient: string;
  type: string;
  status: JobStatus;
  createdAt: string;
  updatedAt: string;
  parentId: string | null;
  certificate: Certificate | null;
  rejection: string | null;
  needsAttention: boolean;
};
export type History = {
  at: string;
  actor: string;
  action: string;
  message: string;
  attemptId: string | null;
  eventId: string | null;
};
export type ProblemState = 'ACTIVE' | 'DEFERRED' | 'RESOLVED';
export type ProblemKind = 'DELIVERY' | 'DELAY' | 'RECONCILIATION' | 'PROTOCOL' | 'CONFLICT' | 'INBOUND';
export type Problem = {
  id: string;
  jobId: string | null;
  kind: ProblemKind;
  state: ProblemState;
  reason: string;
  createdAt: string;
  updatedAt: string;
  version: number;
  deferUntil: string | null;
  deferReason: string | null;
  canClose: boolean;
};
export type Snapshot = {
  operationId: string;
  recipient: string;
  type: string;
  version: number;
  status: Exclude<JobStatus, 'QUEUED'>;
  certificate: Certificate | null;
  rejection: string | null;
};
export type Exchange = {
  job: Job;
  external: Snapshot | null;
  externalObservedAt: string | null;
  checkedAt: string | null;
  checkOutcome: 'FOUND' | 'NOT_FOUND' | 'UNKNOWN' | null;
  nextAttemptAt: string | null;
  canRetry: boolean;
  canReconcile: boolean;
  problems: Problem[];
  history: History[];
};
export type JobDetail = { job: Job; childIds: string[]; history: History[] };
export type ProblemDetail = { problem: Problem; exchange: Exchange | null; history: History[] };
export type Page<T> = { items: T[]; total: number; page: number; size: number };
export type CreateIntent = { requestId: string; recipient: string; type: string; parentId: string | null };

export class ApiError extends Error {
  constructor(public readonly status: number, message: string, public readonly code = '') {
    super(message);
  }
}

export async function api<T>(
  path: string,
  { token, onUnauthorized, method = 'GET', body, signal }: {
    token?: string;
    onUnauthorized?: () => void;
    method?: 'GET' | 'POST' | 'DELETE';
    body?: unknown;
    signal?: AbortSignal;
  } = {},
): Promise<T> {
  const headers = new Headers({ Accept: 'application/json' });
  if (token) headers.set('Authorization', 'Bearer ' + token);
  if (body !== undefined) headers.set('Content-Type', 'application/json');
  let response: Response;
  try {
    response = await fetch('/api' + path, {
      method, headers, body: body === undefined ? undefined : JSON.stringify(body),
      signal, cache: 'no-store',
    });
  } catch (error) {
    if (signal?.aborted) throw error;
    throw new ApiError(0, 'Нет связи с приложением. Проверьте подключение и повторите попытку.');
  }
  if (!response.ok) {
    const data = await response.json().catch(() => null);
    if (response.status === 401 && token) onUnauthorized?.();
    throw new ApiError(
      response.status,
      typeof data?.message === 'string' ? data.message : 'Не удалось получить ответ приложения.',
      typeof data?.code === 'string' ? data.code : '',
    );
  }
  if (response.status === 204) return undefined as T;
  try {
    return await response.json() as T;
  } catch {
    throw new ApiError(0, 'Получен некорректный ответ. Результат операции пока неизвестен.');
  }
}

export function query(path: string, parameters: Record<string, string | number | undefined>) {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(parameters)) {
    if (value !== undefined && value !== '') params.set(key, String(value));
  }
  return path + '?' + params.toString();
}

export function errorMessage(error: unknown) {
  return error instanceof ApiError ? error.message : 'Произошла ошибка. Повторите попытку.';
}
