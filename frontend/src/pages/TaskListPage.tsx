import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import StudioIcon from '../components/StudioIcon';
import VideoStatus from '../components/VideoStatus';
import { apiMessage, deleteTask, getTasks } from '../services/api';
import { SCENE_MODE_OPTIONS, type TaskListItem } from '../types/task';
import { shouldPollTaskList } from '../utils/taskPolling';
import { formatCreatedAt, formatTaskDuration } from '../utils/taskTime';

export default function TaskListPage() {
  const [list, setList] = useState<{ items: TaskListItem[]; total: number; page_size: number }>();
  const [page, setPage] = useState(1);
  const [reload, setReload] = useState(0);
  const [error, setError] = useState('');
  const [taskToDelete, setTaskToDelete] = useState<TaskListItem>();
  const [deleteError, setDeleteError] = useState('');
  const [deleting, setDeleting] = useState(false);

  useEffect(() => {
    let current = true;
    let timer: ReturnType<typeof setTimeout>;
    async function load() {
      try {
        const data = await getTasks(page);
        if (!current) return;
        setList(data);
        setError('');
        if (shouldPollTaskList(data.items)) timer = setTimeout(load, 3000);
      } catch (problem) {
        if (current) setError(apiMessage(problem, '无法加载视频任务，请检查后端连接。'));
      }
    }
    void load();
    return () => { current = false; clearTimeout(timer); };
  }, [page, reload]);

  async function confirmDelete() {
    if (!taskToDelete || deleting) return;
    setDeleting(true);
    setDeleteError('');
    try {
      await deleteTask(taskToDelete.id);
      setTaskToDelete(undefined);
      if (list?.items.length === 1 && page > 1) changePage(page - 1);
      else setReload(value => value + 1);
    } catch (problem) {
      setDeleteError(apiMessage(problem, '删除失败，请重试。'));
    } finally {
      setDeleting(false);
    }
  }

  function changePage(next: number) {
    setList(undefined);
    setError('');
    setPage(next);
  }

  const pages = list ? Math.max(1, Math.ceil(list.total / list.page_size)) : 1;
  return (
    <>
      <header className="page-heading">
        <div><h1>视频裁切</h1><p>分析长视频，选出值得保留的片段并在本地导出。</p></div>
        <Link className="btn-primary" to="/upload"><StudioIcon name="plus" />新建任务</Link>
      </header>
      <section className="surface">
        <div className="section-heading"><h2>视频任务</h2>{list && <span className="muted">{list.total} 条</span>}</div>
        {error ? <div className="empty-state" role="status">
          <StudioIcon name="video" /><h3>{error}</h3>
          <button className="btn-secondary" onClick={() => { setError(''); setReload(value => value + 1); }}>重新连接</button>
        </div> : !list ? <p className="empty-state" role="status">正在加载视频任务…</p> : !list.items.length ?
          <div className="empty-state">
            <StudioIcon name="video" /><h3>还没有视频任务</h3>
            <p>选择一个本地视频，生成带时间范围的候选片段。</p>
            <Link className="btn-secondary" to="/upload">新建任务</Link>
          </div> :
          <div className="table-scroll"><table className="studio-table">
            <thead><tr><th>任务名称</th><th>场景</th><th>时长</th><th>状态</th><th>创建时间</th><th><span className="sr-only">操作</span></th></tr></thead>
            <tbody>{list.items.map(task => <tr key={task.id}>
              <td><Link className="table-title" to={'/tasks/' + task.id}><StudioIcon name="video" />{task.video_filename}</Link></td>
              <td>{SCENE_MODE_OPTIONS.find(scene => scene.value === task.scene_mode)?.label ?? '—'}</td>
              <td className="tabular">{formatTaskDuration(task.video_duration) ?? '—'}</td>
              <td><VideoStatus status={task.status} /></td>
              <td className="tabular">{formatCreatedAt(task.created_at)}</td>
              <td><button className="btn-quiet" aria-label={'删除 ' + task.video_filename} onClick={() => {
                setDeleteError(''); setTaskToDelete(task);
              }}>删除</button></td>
            </tr>)}</tbody>
          </table></div>}
        {pages > 1 && <nav className="pagination" aria-label="视频任务分页">
          <button className="btn-secondary" disabled={page <= 1} onClick={() => changePage(page - 1)}>上一页</button>
          <span>{page} / {pages}</span>
          <button className="btn-secondary" disabled={page >= pages} onClick={() => changePage(page + 1)}>下一页</button>
        </nav>}
      </section>
      {taskToDelete && <dialog open className="studio-dialog" aria-labelledby="delete-title">
        <div className="surface dialog-panel">
          <h2 id="delete-title">删除视频任务？</h2>
          <p>删除「{taskToDelete.video_filename}」后，它将从任务列表移除。</p>
          {deleteError && <p className="form-error" role="alert">{deleteError}</p>}
          <div className="button-row">
            <button className="btn-secondary" autoFocus disabled={deleting} onClick={() => setTaskToDelete(undefined)}>取消</button>
            <button className="btn-danger" disabled={deleting} onClick={confirmDelete}>{deleting ? '正在删除…' : '确认删除'}</button>
          </div>
        </div>
      </dialog>}
    </>
  );
}
