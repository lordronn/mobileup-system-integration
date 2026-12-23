import { useCallback, useEffect, useRef, useState } from 'react';
import { errorMessage } from './api';
import { useSession } from './session';

export const POLL_INTERVAL = 4000;
type Resource<T> = { path: string; data: T | null; error: string | null; updatedAt: number | null; loading: boolean };

export function useResource<T>(path: string) {
  const { request } = useSession();
  const [result, setResult] = useState<Resource<T>>({
    path, data: null, error: null, updatedAt: null, loading: true,
  });
  const [generation, setGeneration] = useState(0);
  const active = useRef<AbortController | null>(null);
  const refresh = useCallback(() => {
    active.current?.abort();
    setGeneration(value => value + 1);
  }, []);

  useEffect(() => {
    let stopped = false;
    let timer: number | undefined;

    async function read() {
      if (stopped) return;
      const controller = new AbortController();
      active.current = controller;
      setResult(previous => previous.path === path
        ? { ...previous, loading: true }
        : { path, data: null, error: null, updatedAt: null, loading: true });
      // A stalled connection should produce a visible error and release the poll.
      const timeout = window.setTimeout(() => controller.abort('timeout'), 3500);
      try {
        const data = await request<T>(path, { signal: controller.signal });
        if (!stopped && active.current === controller && !controller.signal.aborted) {
          setResult({ path, data, error: null, updatedAt: Date.now(), loading: false });
        }
      } catch (error) {
        if (!stopped && active.current === controller && (!controller.signal.aborted || controller.signal.reason === 'timeout')) {
          const message = controller.signal.aborted ? 'Превышено время ожидания ответа.' : errorMessage(error);
          setResult(previous => ({ ...previous, path, loading: false, error: message }));
        }
      } finally {
        window.clearTimeout(timeout);
      }
    }

    void read();
    timer = window.setInterval(() => {
      if (active.current && !active.current.signal.aborted) active.current.abort();
      void read();
    }, POLL_INTERVAL);
    return () => {
      stopped = true;
      window.clearInterval(timer);
      active.current?.abort();
    };
  }, [path, request, generation]);

  const view = result.path === path ? result : { data: null, error: null, loading: true, updatedAt: null };
  return { ...view, refresh };
}
