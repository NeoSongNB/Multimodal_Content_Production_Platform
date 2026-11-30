import { useEffect, useRef, useState, type FormEvent } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import StudioIcon from '../components/StudioIcon';
import ReferenceAssets from '../components/ReferenceAssets';
import { apiMessage, getClips, getTasks } from '../services/api';
import type { ContentInput } from '../types/content';
import type { TaskClip, TaskListItem } from '../types/task';
import { formatClipTime } from '../utils/clipTime';
import { contentApi as service } from '../services/contentApi';

export default function ContentNewPage() {
  const [search] = useSearchParams();
  const navigate = useNavigate();
  const [taskId, setTaskId] = useState(() => search.get('task') ?? '');
  const [clipIds, setClipIds] = useState(() => [...new Set(search.getAll('clip'))].slice(0, 20));
  const [assetIds, setAssetIds] = useState(() => [...new Set(search.getAll('asset'))].slice(0, 12));
  const [tasks, setTasks] = useState<TaskListItem[]>([]);
  const [taskPage, setTaskPage] = useState(1);
  const [moreTasks, setMoreTasks] = useState(false);
  const [clips, setClips] = useState<TaskClip[]>([]);
  const [loadingClips, setLoadingClips] = useState(Boolean(taskId));
  const [sourcesOpen, setSourcesOpen] = useState(Boolean(taskId));
  const [sourceError, setSourceError] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const attempt = useRef<{ fingerprint: string; key: string } | null>(null);
  const submission = useRef<AbortController | null>(null);

  useEffect(() => () => submission.current?.abort(), []);

  useEffect(() => {
    if (!sourcesOpen) return;
    let current = true;
    void getTasks(taskPage).then(data => {
      if (!current) return;
      setTasks(data.items);
      setMoreTasks(taskPage * data.page_size < data.total);
    }).catch(() => { if (current) setSourceError('无法读取视频任务，可先创建独立图文。'); });
    return () => { current = false; };
  }, [sourcesOpen, taskPage]);

  useEffect(() => {
    if (!taskId) return;
    let current = true;
    void getClips(taskId).then(data => {
      if (!current) return;
      setClips(data);
      setClipIds(ids => ids.filter(id => data.some(clip => clip.id === id)));
      setLoadingClips(false);
    }).catch(() => {
      if (!current) return;
      setLoadingClips(false);
      setSourceError('这个任务的片段暂时不可用，请更换或清除引用。');
      setClipIds([]);
    });
    return () => { current = false; };
  }, [taskId]);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (submission.current) return;
    const data = new FormData(event.currentTarget);
    const input: ContentInput = {
      topic_direction: String(data.get('direction')).trim(),
      topic_count: Number(data.get('topics') ?? 5),
      article_length: { min_words: Number(data.get('min') ?? 800), max_words: Number(data.get('max') ?? 1200) },
      image_count: Number(data.get('images') ?? 3),
      target_platform: String(data.get('platform') ?? '').trim() || undefined,
      article_tone: String(data.get('tone') ?? '').trim() || undefined,
      ...(clipIds.length ? { video_task_id: taskId, clip_ids: clipIds } : {}),
      ...(assetIds.length ? { reference_asset_ids: assetIds } : {}),
    };
    if (!input.topic_direction || input.article_length.min_words > input.article_length.max_words) {
      setError('请填写选题方向，并确认字数上限不小于下限。');
      return;
    }
    const fingerprint = JSON.stringify(input);
    if (attempt.current?.fingerprint !== fingerprint) attempt.current = { fingerprint, key: crypto.randomUUID() };
    const controller = new AbortController();
    submission.current = controller;
    setBusy(true);
    setError('');
    try {
      const run = await service.create(input, attempt.current.key, controller.signal);
      if (!controller.signal.aborted) navigate('/content/' + run.workflow_id);
    } catch (problem) {
      if (!controller.signal.aborted) setError(apiMessage(problem, '创建失败，请检查图文服务和表单数据。'));
    } finally {
      submission.current = null;
      if (!controller.signal.aborted) setBusy(false);
    }
  }

  return (
    <>
      <Link className="back-link" to="/content"><StudioIcon name="back" />工作流列表</Link>
      <header className="page-heading"><div><h1>新建图文</h1><p>填写一个方向，也可以引用片段方案和已有素材。</p></div></header>
      <form className="surface editorial-form form-stack" onSubmit={submit}>
        <label>选题方向<textarea name="direction" rows={4} maxLength={300} required placeholder="例如：把一场产品直播拆成三条可以独立发布的内容" /></label>
        <details className="form-disclosure">
          <summary>创作设置</summary>
          <div className="form-grid">
            <label>目标平台<input name="platform" maxLength={50} defaultValue="小红书" /></label>
            <label>文章语气<input name="tone" maxLength={200} placeholder="例如：实用、口语化" /></label>
            <label>候选数量<input name="topics" type="number" min={1} step={1} max={12} defaultValue={5} required /></label>
            <label>配图数量<input name="images" type="number" min={1} step={1} max={6} defaultValue={3} required /></label>
            <label>最少字数<input name="min" type="number" min={1} max={4000} step={1} defaultValue={800} required /></label>
            <label>最多字数<input name="max" type="number" min={1} max={4000} step={1} defaultValue={1200} required /></label>
          </div>
        </details>
        <details className="form-disclosure" open={sourcesOpen} onToggle={event => setSourcesOpen(event.currentTarget.open)}>
          <summary>视频片段参考 {clipIds.length > 0 && <span className="muted">已选 {clipIds.length} 段</span>}</summary>
          <div className="form-stack">
            <label>视频任务<select value={taskId} onChange={event => {
              setTaskId(event.target.value); setClipIds([]); setClips([]); setSourceError(''); setLoadingClips(Boolean(event.target.value));
            }}>
              <option value="">不引用视频</option>
              {taskId && !tasks.some(task => task.id === taskId) && <option value={taskId}>当前引用任务</option>}
              {tasks.map(task => <option key={task.id} value={task.id} disabled={task.status !== 'completed'}>{task.video_filename}</option>)}
            </select></label>
            {(taskPage > 1 || moreTasks) && <div className="button-row">
              <button type="button" className="btn-secondary" disabled={taskPage === 1} onClick={() => setTaskPage(taskPage - 1)}>上一页任务</button>
              <button type="button" className="btn-secondary" disabled={!moreTasks} onClick={() => setTaskPage(taskPage + 1)}>下一页任务</button>
            </div>}
            {sourceError && <p role="status" className="muted">{sourceError}</p>}
            {loadingClips ? <p role="status">正在读取片段…</p> : clips.map(clip => <label className="choice-row" key={clip.id}>
              <input type="checkbox" checked={clipIds.includes(clip.id)} disabled={clipIds.length >= 20 && !clipIds.includes(clip.id)} onChange={event => setClipIds(ids =>
                event.target.checked ? [...ids, clip.id] : ids.filter(id => id !== clip.id))} />
              <span>{clip.title}<small>{formatClipTime(clip.start_time)} – {formatClipTime(clip.end_time)}</small></span>
            </label>)}
          </div>
        </details>
        <ReferenceAssets ids={assetIds} onChange={setAssetIds} />
        {error && <p role="alert" className="form-error">{error}</p>}
        <div className="form-actions"><Link className="btn-secondary" to="/content">取消</Link>
          <button className="btn-primary" disabled={busy || loadingClips}>{busy ? '正在创建…' : '生成候选选题'}</button></div>
      </form>
    </>
  );
}
