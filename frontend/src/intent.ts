import type { CreateIntent } from './api';

const keyFor = (username: string) => 'certificates.intent.' + username;

export function loadIntent(username: string): CreateIntent | null {
  const stored = sessionStorage.getItem(keyFor(username));
  if (!stored) return null;
  try {
    return JSON.parse(stored) as CreateIntent;
  } catch {
    return null;
  }
}

export function saveIntent(username: string, intent: CreateIntent) {
  sessionStorage.setItem(keyFor(username), JSON.stringify(intent));
}

export function clearIntent(username: string, requestId: string) {
  if (loadIntent(username)?.requestId === requestId) {
    sessionStorage.removeItem(keyFor(username));
  }
}

export function createIntent(recipient: string, type: string, parentId: string | null): CreateIntent {
  return { requestId: crypto.randomUUID(), recipient: recipient.trim(), type: type.trim(), parentId };
}

export function validateText(value: string, max: number) {
  const trimmed = value.trim();
  return trimmed.length > 0 && [...trimmed].length <= max && !/[\p{Cc}]/u.test(trimmed);
}
