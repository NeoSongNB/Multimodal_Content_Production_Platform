import { useEffect, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { EmptyState, ErrorState, LoadingSkeleton } from '../components/AsyncState';
import StudioIcon from '../components/StudioIcon';
import ConfirmDialog from '../components/ConfirmDialog';
import VideoStatus from '../components/VideoStatus';
import { apiMessage, apiStatus, deleteTask, getTasks } from '../services/api';
import type { TaskListItem } from '../types/task';
import { lastPage, pageParams, readPage } from '../utils/pagination';
import { LIST_POLL_INTERVAL_MS, listPollRetryDelay, shouldPollTaskList } from '../utils/taskPolling';
import { formatCreatedAt, formatTaskDuration } from '../utils/taskTime';

export default function TaskListPage() {
  const [list, setList] = useState<{ items: TaskListItem[]; total: number; page_size: number }>();
  const [params, setParams] = useSearchParams();
  const page = readPage(params.get('page'), 1000000);
  const [loadedPage, setLoadedPage] = useState<number>();
  const [refreshing, setRefreshing] = useState(false);
  const [reload, setReload] = useState(0);
  const [error, setError] = useState('');
  const [taskToDelete, setTaskToDelete] = useState<TaskListItem>();
  const [deleteError, setDeleteError] = useState('');
  const [deleting, setDeleting] = useState(false);
  const [feedback, setFeedback] = useState('');

  useEffect(() => {
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    let polling = false;
    let delay = LIST_POLL_INTERVAL_MS;
    async function load() {
      try {
        const data = await getTasks(page, controller.signal);
        if (controller.signal.aborted) return;
        const last = lastPage(data.total, data.page_size);
        if (page > last) {
          setParams(current => pageParams(current, last), { replace: true });
          return;
        }
        setList(data);
        setLoadedPage(page);
        setRefreshing(false);
        setError('');
        polling = shouldPollTaskList(data.items);
        delay = LIST_POLL_INTERVAL_MS;
        if (polling) timer = setTimeout(load, delay);
      } catch (problem) {
        if (controller.signal.aborted) return;
        setError(apiMessage(problem, '无法加载视频任务，请检查后端连接。'));
        setRefreshing(false);
        const retryDelay = listPollRetryDelay(apiStatus(problem), delay);
        if (polling && retryDelay !== undefined) {
          delay = retryDelay;
          timer = setTimeout(load, delay);
        }
      }
    }
    void load();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [page, reload, setParams]);

  async function confirmDelete() {
    if (!taskToDelete || deleting) return;
    setDeleting(true);
    setDeleteError('');
    try {
      await deleteTask(taskToDelete.id);
      setTaskToDelete(undefined);
      setFeedback('已删除「' + taskToDelete.video_filename + '」。');
      if (list?.items.length === 1 && page > 1) changePage(page - 1);
      else retryLoad();
    } catch (problem) {
      setDeleteError(apiMessage(problem, '删除失败，请重试。'));
    } finally {
      setDeleting(false);
    }
  }

  function retryLoad() {
    setRefreshing(true);
    setError('');
    setReload(value => value + 1);
  }

  function changePage(next: number) {
    setError('');
    setParams(current => pageParams(current, next));
  }

  const pending = refreshing || (loadedPage !== page && !error);
  const pages = list ? lastPage(list.total, list.page_size) : 1;
  return (
    <>
      <header className="page-heading">
        <div><h1>视频裁切</h1><p>分析长视频，选出值得保留的片段并在本地导出。</p></div>
        <Link className="btn-primary" to="/upload"><StudioIcon name="plus" />新建任务</Link>
      </header>
      <section className="surface">
        <div className="section-heading"><h2>视频任务</h2>{list && <span className="muted">{list.total} 条</span>}</div>
        {error && list && <div className="inline-feedback is-error" role="status">
          {error} <button type="button" className="btn-quiet" onClick={retryLoad}>重新连接</button>
        </div>}
        {feedback && <p className="inline-feedback" role="status">{feedback}</p>}
        <div className="list-reserve" aria-busy={list ? pending : undefined}>
          {!list ? (error ? <ErrorState message={error} onRetry={retryLoad} />
            : <LoadingSkeleton variant="table" label="正在加载视频任务…" />) : list.items.length === 0 ?
            <EmptyState icon="video" title="还没有视频任务" description="选择一个本地视频，生成带时间范围的候选片段。">
              <Link className="btn-secondary" to="/upload">新建任务</Link>
            </EmptyState> :
            <div className="table-scroll" role="region" aria-label="视频任务表格" tabIndex={0}><table className="studio-table">
              <thead><tr><th>任务名称</th><th>时长</th><th>状态</th><th>创建时间</th><th aria-label="操作" /></tr></thead>
              <tbody>{list.items.map(task => <tr key={task.id}>
                <td><Link className="table-title" to={'/tasks/' + task.id}><StudioIcon name="video" />{task.video_filename}</Link></td>
                <td className="tabular">{formatTaskDuration(task.video_duration) ?? '—'}</td>
                <td><VideoStatus status={task.status} /></td>
                <td className="tabular">{formatCreatedAt(task.created_at)}</td>
                <td><button className="btn-quiet" disabled={pending || loadedPage !== page} aria-label={'删除 ' + task.video_filename} onClick={() => {
                  setFeedback(''); setDeleteError(''); setTaskToDelete(task);
                }}>删除</button></td>
              </tr>)}</tbody>
            </table></div>}
        </div>
        {pending && list && <p className="inline-feedback" role="status">正在更新…</p>}
        {pages > 1 && <nav className="pagination" aria-label="视频任务分页">
          <button className="btn-secondary" disabled={page <= 1 || pending} onClick={() => changePage(page - 1)}>上一页</button>
          <span className="tabular">{loadedPage ?? page} / {pages}</span>
          <button className="btn-secondary" disabled={page >= pages || pending} onClick={() => changePage(page + 1)}>下一页</button>
        </nav>}
      </section>
      <ConfirmDialog open={!!taskToDelete} title="删除视频任务？"
        description={'删除「' + (taskToDelete?.video_filename ?? '') + '」后，它将从任务列表移除。'}
        confirmLabel="确认删除" pendingLabel="正在删除…" pending={deleting} error={deleteError}
        onClose={() => setTaskToDelete(undefined)} onConfirm={() => void confirmDelete()} />
    </>
  );
}
