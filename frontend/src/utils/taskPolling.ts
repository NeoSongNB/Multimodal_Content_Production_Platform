const TERMINAL_TASK_STATUSES = new Set(['done', 'completed', 'failed']);
export const LIST_POLL_INTERVAL_MS = 3000;

export function shouldPollTaskList(tasks: Array<{ status: string }>): boolean {
  return tasks.some((task) => !TERMINAL_TASK_STATUSES.has(task.status));
}

export function listPollRetryDelay(status: number | undefined, delay: number): number | undefined {
  if (status === undefined || status === 408 || status === 429 || status >= 500) {
    return Math.min(delay * 2, 30000);
  }
}
