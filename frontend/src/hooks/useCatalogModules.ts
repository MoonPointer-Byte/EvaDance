import { useCallback, useEffect, useRef, useState } from 'react';
import { api, type ModuleItem } from '../api/client';

type CacheEntry = {
  items: ModuleItem[];
  fetchedAt: number;
};

const cache = new Map<string, CacheEntry>();
const inflight = new Map<string, Promise<ModuleItem[]>>();

function cacheKey(category?: string) {
  return category || '__all__';
}

async function fetchModules(category?: string, signal?: AbortSignal): Promise<ModuleItem[]> {
  const key = cacheKey(category);
  const existing = inflight.get(key);
  if (existing) return existing;

  const promise = api.catalog
    .modules(category)
    .then((res) => {
      const items = res.items || [];
      cache.set(key, { items, fetchedAt: Date.now() });
      return items;
    })
    .finally(() => {
      inflight.delete(key);
    });

  inflight.set(key, promise);
  if (signal?.aborted) {
    // still let the shared request complete to warm cache; caller ignores result
  }
  return promise;
}

/** 预热目录缓存（布局挂载时调用，切换一级页即时出卡）。 */
export function prefetchCatalog(categories: Array<string | undefined> = [undefined, 'tools', 'automation']) {
  for (const cat of categories) {
    void fetchModules(cat).catch(() => undefined);
  }
}

export function useCatalogModules(category?: string) {
  const key = cacheKey(category);
  const cached = cache.get(key);
  const [modules, setModules] = useState<ModuleItem[]>(cached?.items ?? []);
  const [loading, setLoading] = useState(!cached);
  const [error, setError] = useState('');
  const attemptRef = useRef(0);

  const load = useCallback(
    async (opts?: { force?: boolean }) => {
      const force = Boolean(opts?.force);
      if (!force) {
        const hit = cache.get(key);
        if (hit) {
          setModules(hit.items);
          setLoading(false);
          setError('');
        }
      } else {
        cache.delete(key);
      }

      const attempt = ++attemptRef.current;
      if (!cache.has(key)) setLoading(true);
      setError('');

      const maxTries = 4;
      let lastErr: unknown;
      for (let i = 0; i < maxTries; i++) {
        try {
          const items = await fetchModules(category);
          if (attempt !== attemptRef.current) return;
          setModules(items);
          setLoading(false);
          setError('');
          return;
        } catch (e) {
          lastErr = e;
          // 指数退避：后端被本机 ASR 占满时短暂重试
          await new Promise((r) => setTimeout(r, 400 * 2 ** i));
          if (attempt !== attemptRef.current) return;
        }
      }
      if (attempt !== attemptRef.current) return;
      setLoading(false);
      if (!cache.has(key)) setModules([]);
      setError(
        lastErr instanceof Error && lastErr.message
          ? lastErr.message
          : '功能目录加载失败，请确认 EvaDance 后端已启动。',
      );
    },
    [category, key],
  );

  useEffect(() => {
    void load();
  }, [load]);

  return {
    modules,
    loading,
    error,
    reload: () => load({ force: true }),
  };
}
