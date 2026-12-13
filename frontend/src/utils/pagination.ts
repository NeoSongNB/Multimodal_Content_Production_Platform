export function readPage(value: string | null, limit: number): number {
  if (!value || /[^0-9]/.test(value)) return 1;
  return Math.max(1, Math.min(limit, Number(value)));
}

export function lastPage(total: number, pageSize: number): number {
  return Math.max(1, Math.ceil(total / pageSize));
}

export function pageParams(params: URLSearchParams, page: number): URLSearchParams {
  const next = new URLSearchParams(params);
  if (page === 1) next.delete('page');
  else next.set('page', String(page));
  return next;
}
