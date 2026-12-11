import { zipSync } from 'fflate';
import { Fragment, useEffect, useRef, useState } from 'react';
import { Link, useLocation, useParams } from 'react-router-dom';
import { ErrorState, LoadingSkeleton } from '../components/AsyncState';
import ProgressIndicator from '../components/ProgressIndicator';
import { useUnsavedChanges } from '../utils/useUnsavedChanges';
import ClipCard from '../components/ClipCard';
import ClipTranscript from '../components/ClipTranscript';
import LocalClipExportModal from '../components/LocalClipExportModal';
import StudioIcon from '../components/StudioIcon';
import VideoStatus from '../components/VideoStatus';
import VideoEvidencePanel from '../components/VideoEvidencePanel';
import {
  apiMessage, apiStatus, getSupplementalClips, getTask, getTranscript, renameTask, retryTask, saveClipSelection, subscribeTaskProgress,
  type ProgressUpdate, type TranscriptSegment,
} from '../services/api';
import { archiveFile, assetError, getClipAssets, type UploadJob } from '../services/assets';
import { exportVideoClipsLocally, type LocalClipExportProgress } from '../services/videoClipExporter';
import type { TaskClip, TaskDetail } from '../types/task';
import { formatClipRange, getClipDisplayRange } from '../utils/clipTime';
import { buildClipArchiveName } from '../utils/localClipExport';
import { formatCreatedAt, formatTaskDuration } from '../utils/taskTime';

export default function TaskDetailPage() {
  const { taskId = '' } = useParams();
  const { hash } = useLocation();
  const [task, setTask] = useState<TaskDetail>();
  const [loadError, setLoadError] = useState('');
  const [connectionBusy, setConnectionBusy] = useState(false);
  const [queue, setQueue] = useState<number | null>(null);
  const [error, setError] = useState('');
  const [reloading, setReloading] = useState(0);
  const [retrying, setRetrying] = useState(false);
  const [needsUpload, setNeedsUpload] = useState(false);
  const [newName, setNewName] = useState<string | null>(null);
  const [nameNotice, setNameNotice] = useState('');
  useUnsavedChanges(newName !== null && newName !== task?.video_filename);
  const [savingName, setSavingName] = useState(false);
  const [savingSelection, setSavingSelection] = useState(false);
  const [supplementalError, setSupplementalError] = useState(false);
  const [supplementalRetry, setSupplementalRetry] = useState(0);
  const [exportOpen, setExportOpen] = useState(false);
  const [exportSession, setExportSession] = useState(0);
  const [archivedClips, setArchivedClips] = useState<Record<string, string>>({});
  const [archiving, setArchiving] = useState(false);
  const [archives, setArchives] = useState<{ job: UploadJob; status: string; id?: string; failed?: boolean }[]>([]);
  const [exportMessage, setExportMessage] = useState('');
  const [exportProgress, setExportProgress] = useState<LocalClipExportProgress | null>(null);
  const [exporting, setExporting] = useState(false);
  const clipExport = useRef<AbortController | null>(null);
  const [transcriptOpen, setTranscriptOpen] = useState(false);
  const [evidenceOpen, setEvidenceOpen] = useState(false);
  const [evidenceClipId, setEvidenceClipId] = useState<string>();
  const [transcript, setTranscript] = useState<TranscriptSegment[]>();
  const [transcriptError, setTranscriptError] = useState('');
  const [transcriptReload, setTranscriptReload] = useState(0);
  const active = Boolean(task && !['completed', 'failed'].includes(task.status));
  const ready = task?.status === 'completed';
  const needsSupplemental = ready && (!task.analysis_mode || task.analysis_mode === 'audio_only') &&
    !task.clips.some(clip => clip.is_supplemental);
  const multimodal = task?.analysis_mode === 'multimodal' || task?.analysis_mode === 'visual_only';
  const transcribing = task?.status === 'transcribing' && !multimodal;
  const canViewTranscript = Boolean(task && ['analyzing', 'saving_results', 'completed', 'failed'].includes(task.status));

  useEffect(() => {
    const controller = new AbortController();
    void getTask(taskId, controller.signal).then(data => {
      if (!controller.signal.aborted) { setTask(data); setLoadError(''); }
    }).catch(problem => {
      if (!controller.signal.aborted) setLoadError(apiStatus(problem) === 404 ? '视频任务不存在或不可访问。' : apiMessage(problem, '无法读取视频任务。'));
    });
    return () => controller.abort();
  }, [taskId, reloading]);

  useEffect(() => {
    if (!needsSupplemental) return;
    const controller = new AbortController();
    void getSupplementalClips(taskId, controller.signal).then(clips => {
      if (controller.signal.aborted || clips.length === 0) return;
      setTask(current => {
        if (!current || current.status !== 'completed') return current;
        const existing = new Set(current.clips.map(clip => clip.id));
        return { ...current, clips: [...current.clips, ...clips.filter(clip => !existing.has(clip.id))] };
      });
    }).catch(() => {
      if (!controller.signal.aborted) setSupplementalError(true);
    });
    return () => controller.abort();
  }, [needsSupplemental, supplementalRetry, taskId]);

  useEffect(() => () => clipExport.current?.abort(), []);

  useEffect(() => {
    if (!ready) return;
    const controller = new AbortController();
    void getClipAssets(taskId, controller.signal).then(data => {
      if (!controller.signal.aborted) setArchivedClips(current => ({ ...data, ...current }));
    }).catch(() => {
      // Asset discovery must not block clipping or uploading a new result.
    });
    return () => controller.abort();
  }, [ready, taskId]);

  useEffect(() => {
    if (ready && hash.startsWith('#clip-')) document.getElementById(hash.slice(1))?.scrollIntoView({ block: 'center' });
  }, [ready, hash]);

  useEffect(() => {
    if (!active) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    let frame: number | undefined;
    let pending: ProgressUpdate | undefined;
    const terminal = (status: string) => ['completed', 'failed'].includes(status);
    async function refresh() {
      const fresh = await getTask(taskId, controller.signal);
      if (!controller.signal.aborted) { setTask(fresh); setLoadError(''); }
      return terminal(fresh.status);
    }
    async function connect() {
      try {
        if (await refresh() || controller.signal.aborted) return;
        await subscribeTaskProgress(taskId, update => {
          if (terminal(update.status) || controller.signal.aborted) return;
          pending = { ...update, branch_status: update.branch_status ?? pending?.branch_status };
          if (frame !== undefined) return;
          frame = requestAnimationFrame(() => {
            frame = undefined;
            const latest = pending;
            pending = undefined;
            if (!latest || controller.signal.aborted) return;
            setConnectionBusy(false);
            setQueue(latest.queue_position ?? null);
            setTask(current => {
              const branch = latest.branch_status ?? current?.branch_status;
              if (!current || (current.status === latest.status && current.progress === latest.progress &&
                  current.progress_message === latest.message &&
                  JSON.stringify(current.branch_status) === JSON.stringify(branch))) return current;
              return { ...current, status: latest.status, progress: latest.progress, progress_message: latest.message, branch_status: branch };
            });
          });
        }, controller.signal);
        if (frame !== undefined) cancelAnimationFrame(frame);
        frame = undefined;
        pending = undefined;
        if (!controller.signal.aborted && await refresh()) return;
        if (!controller.signal.aborted) setConnectionBusy(true);
      } catch (problem) {
        if (frame !== undefined) cancelAnimationFrame(frame);
        frame = undefined;
        pending = undefined;
        if (controller.signal.aborted) return;
        if (apiStatus(problem) === 404) {
          setTask(undefined);
          setLoadError('视频任务不存在或不可访问。');
          return;
        }
        setConnectionBusy(true);
      }
      if (!controller.signal.aborted) timer = setTimeout(connect, 2000);
    }
    void connect();
    return () => {
      controller.abort();
      clearTimeout(timer);
      if (frame !== undefined) cancelAnimationFrame(frame);
    };
  }, [taskId, active]);

  useEffect(() => {
    if (!transcriptOpen || !canViewTranscript) return;
    const controller = new AbortController();
    void getTranscript(taskId, controller.signal).then(data => {
      if (!controller.signal.aborted) { setTranscript(data); setTranscriptError(''); }
    }).catch(problem => {
      if (!controller.signal.aborted) setTranscriptError(apiMessage(problem, '无法读取转录。'));
    });
    return () => controller.abort();
  }, [taskId, transcriptOpen, canViewTranscript, transcriptReload]);

  async function saveName() {
    if (!newName?.trim() || savingName) return;
    setSavingName(true);
    setError('');
    setNameNotice('');
    try {
      setTask(await renameTask(taskId, newName.trim()));
      setNewName(null);
      setNameNotice('任务名称已保存。');
    } catch (problem) {
      setError(apiMessage(problem, '无法保存任务名称。'));
    } finally {
      setSavingName(false);
    }
  }

  async function retry() {
    if (retrying) return;
    setRetrying(true);
    setError('');
    setNeedsUpload(false);
    try {
      setTask(await retryTask(taskId));
      setTranscript(undefined);
    } catch (problem) {
      const message = apiMessage(problem, '无法重试，请稍后再试。');
      setError(message);
      if (apiStatus(problem) === 409) {
        setNeedsUpload(message.includes('不可用'));
        void getTask(taskId).then(setTask).catch(() => {});
      }
    } finally {
      setRetrying(false);
    }
  }

  function mergeClips(clips: TaskClip[], selectionOnly = false) {
    const changes = new Map(clips.map(clip => [clip.id, clip]));
    setTask(current => current && ({
      ...current,
      clips: current.clips.map(clip => {
        const updated = changes.get(clip.id);
        if (!updated) return clip;
        return selectionOnly ? { ...clip, is_selected: updated.is_selected } : { ...updated, is_selected: clip.is_selected };
      }),
    }));
  }

  async function selectClips(ids: string[], selected: boolean) {
    if (savingSelection || exporting || !ids.length) return;
    setSavingSelection(true);
    setError('');
    try {
      for (let index = 0; index < ids.length; index += 1000) {
        mergeClips(await saveClipSelection(taskId, ids.slice(index, index + 1000), selected), true);
      }
    } catch (problem) {
      setError(apiMessage(problem, '片段选择保存失败，请重试。'));
    } finally {
      setSavingSelection(false);
    }
  }

  const selectedClips = task?.clips.filter(clip => clip.is_selected) ?? [];

  function downloadBlob(blob: Blob, filename: string) {
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = filename;
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  async function saveArchives(jobs: UploadJob[]) {
    setArchiving(true);
    function update(job: UploadJob, status: string, id?: string, failed = false) {
      setArchives(rows => rows.map(row => row.job.key === job.key ? { job, status, id, failed } : row));
    }
    try {
      for (const job of jobs) {
        try {
          const asset = await archiveFile(job, status => update(job, status));
          update(job, '已归档', asset.id);
          if (job.clipId) {
            const clipId = job.clipId;
            setArchivedClips(current => ({ ...current, [clipId]: asset.id }));
          }
        } catch (problem) {
          update(job, assetError(problem), undefined, true);
        }
      }
    } finally {
      setArchiving(false);
    }
  }

  async function exportClips(file: File, downloadCopy: boolean, archive: boolean) {
    if (!task || !selectedClips.length || clipExport.current || archiving) return;
    const controller = new AbortController();
    clipExport.current = controller;
    setExporting(true);
    setExportMessage('');
    try {
      const result = await exportVideoClipsLocally({
        videoFile: file, clips: selectedClips, videoStartOffset: task.video_start_offset,
        expectedDuration: task.coverage ? task.coverage.source_duration_ms / 1000 : task.video_duration,
        signal: controller.signal, onProgress: setExportProgress,
      });
      const byIndex = new Map(selectedClips.map(clip => [clip.clip_index, clip]));
      const jobs = result.files.map(({ clipIndex, filename, blob }) => {
        const clip = byIndex.get(clipIndex)!;
        return {
          file: blob, key: crypto.randomUUID(), filename, clipId: clip.id, title: clip.title,
          description: clip.summary.slice(0, 2000),
          tags: clip.tags?.map(tag => tag.trim().slice(0, 40)).filter(Boolean).slice(0, 20),
        };
      });
      if (archive) {
        const replacedClips = new Set(jobs.map(job => job.clipId));
        setArchives(rows => [
          ...rows.filter(row => row.failed && !replacedClips.has(row.job.clipId ?? '')),
          ...jobs.map(job => ({ job, status: '等待上传' })),
        ]);
        void saveArchives(jobs);
      }
      setExportOpen(false);
      const clipWarning = result.failed.length ? '裁切失败 ' + result.failed.length + ' 段。' : '';
      setExportMessage(clipWarning);
      if (downloadCopy) {
        try {
          if (selectedClips.length === 1) {
            downloadBlob(jobs[0].file, jobs[0].filename);
          } else {
            const entries = await Promise.all(jobs.map(async job => [job.filename, new Uint8Array(await job.file.arrayBuffer())] as const));
            const bytes = new Uint8Array(zipSync(Object.fromEntries(entries)));
            downloadBlob(new Blob([bytes.buffer], { type: 'application/zip' }), buildClipArchiveName(task.video_filename));
          }
        } catch {
          setExportMessage([clipWarning, '本地下载失败。'].filter(Boolean).join(' '));
        }
      }
    } catch (problem) {
      setExportMessage(controller.signal.aborted ? '已取消裁切。' : apiMessage(problem, '裁切失败。'));
    } finally {
      setExporting(false);
      setExportProgress(null);
      clipExport.current = null;
    }
  }

  const back = <Link className="back-link" to="/tasks"><StudioIcon name="back" />视频任务</Link>;
  if (!task) return <>{back}<section className="surface">
    {loadError ? <ErrorState message={loadError} onRetry={() => { setLoadError(''); setReloading(value => value + 1); }} />
      : <LoadingSkeleton label="正在加载视频任务…" />}
  </section></>;

  const duration = formatTaskDuration(task.video_duration);
  const context = new URLSearchParams({ task: taskId });
  for (const clip of selectedClips) context.append('clip', clip.id);
  return (
    <>
      {back}
      <header className="page-heading">
        <div>
          {newName === null ? <h1>{task.video_filename}</h1> : <form className="button-row" onSubmit={event => {
            event.preventDefault(); void saveName();
          }}>
            <input className="rename-input" aria-label="任务名称" value={newName} required maxLength={500} autoFocus
              onChange={event => setNewName(event.target.value)} disabled={savingName} />
            <button className="btn-primary" disabled={savingName}>{savingName ? '正在保存…' : '保存'}</button>
            <button className="btn-secondary" type="button" disabled={savingName} onClick={() => setNewName(null)}>取消</button>
          </form>}
          <p>{duration && duration + ' · '}{formatCreatedAt(task.created_at)}</p>
        </div>
        <div className="button-row">
          <span role="status"><VideoStatus status={task.status} /></span>
          {newName === null && <button className="btn-secondary" onClick={() => { setNameNotice(''); setNewName(task.video_filename); }}>重命名</button>}
        </div>
      </header>
      {error && <p className="form-error page-error" role="alert">{error}</p>}
      {nameNotice && <p className="inline-feedback page-error" role="status">{nameNotice}</p>}
      {multimodal && <section className="surface work-panel">
        <header className="section-heading">
          <h2>{task.analysis_mode === 'visual_only' ? '仅画面' : '多模态'}分析</h2>
          {canViewTranscript && <button className="btn-quiet" aria-expanded={evidenceOpen}
            onClick={() => {
              setEvidenceClipId(undefined);
              setEvidenceOpen(!evidenceOpen || Boolean(evidenceClipId));
            }}>{evidenceOpen && !evidenceClipId ? '收起时间轴' : '查看时间轴证据'}</button>}
        </header>
        <div className="work-body form-stack">
          <p>{['asr', 'visual'].map(name => {
            const branch = task.branch_status?.[name as 'asr' | 'visual'];
            const labels: Record<string, string> = {
              pending: '等待中', running: '处理中', succeeded: '已获取证据', skipped: '已跳过',
              no_evidence: branch?.reason === 'no_audio_track' ? '无音轨' :
                branch?.reason === 'no_speech' ? '无有效语音' : '无有效证据', failed: '处理失败',
            };
            return (name === 'asr' ? '语音 ' : '画面 ') + (labels[branch?.status ?? 'pending'] ?? '等待中');
          }).join(' · ')}</p>
          {task.coverage && <p className="muted tabular">
            分析范围 {formatClipRange(task.coverage.range_start_ms / 1000, task.coverage.range_end_ms / 1000)} · 保留 {task.coverage.retained_frames} 帧
            {task.coverage.candidate_frames && ' / ' + task.coverage.candidate_frames + ' 候选帧'}
            {Boolean(task.coverage.missing?.length) && ' · ' + task.coverage.missing!.length + ' 项画面分析缺失'}
          </p>}
          {Boolean(task.warnings?.length) && <ul className="muted">
            {task.warnings?.map(warning => <li key={warning}>{warning}</li>)}
          </ul>}
          {task.degraded && ready && <Link className="back-link" to="/upload">新建分析任务</Link>}
          {evidenceOpen && <div id="video-evidence" className="panel-enter">
            {evidenceClipId && <p>所选片段引用的证据</p>}
            <VideoEvidencePanel key={taskId + task.status + (evidenceClipId ?? '')} taskId={taskId} clipId={evidenceClipId} />
          </div>}
        </div>
      </section>}
      {!ready && <section className="surface work-panel">
        <header className="section-heading"><h2>视频分析</h2>{active && !transcribing && <span className="tabular">{task.progress}%</span>}</header>
        <div className="work-body form-stack">
          <p role="status">{task.error_message || task.progress_message}</p>
          {active && <ProgressIndicator value={transcribing ? undefined : task.progress}
            label={transcribing ? '语音转录中' : '视频分析进度'} />}
          {task.status === 'pending' && queue !== null && <p className="muted">你前面有 {queue} 个待处理任务。</p>}
          {connectionBusy && active && <p className="muted" role="status">进度连接已断开，正在重新连接。</p>}
          {task.status === 'failed' && <div className="button-row">
            {needsUpload ? <Link className="btn-primary" to="/upload">重新上传</Link> :
              <button className="btn-primary" disabled={retrying} onClick={() => { void retry(); }}>{retrying ? '正在重试…' : '重试任务'}</button>}
          </div>}
        </div>
      </section>}
      {ready && <div className="detail-grid panel-enter">
        <section className="surface work-panel">
          <div className="section-heading">
            <h2>片段方案 <span className="muted">{task.clips.length}</span></h2>
            {task.clips.length > 0 && <div className="button-row">
              <button className="btn-quiet" disabled={savingSelection || exporting} onClick={() => { void selectClips(task.clips.map(clip => clip.id), true); }}>全选</button>
              <button className="btn-quiet" disabled={savingSelection || exporting || !selectedClips.length} onClick={() => { void selectClips(selectedClips.map(clip => clip.id), false); }}>清除选择</button>
            </div>}
          </div>
          {needsSupplemental && supplementalError && <div className="inline-feedback is-error" role="status">
            无法加载候选外片段。 <button type="button" className="btn-quiet" onClick={() => {
              setSupplementalError(false);
              setSupplementalRetry(attempt => attempt + 1);
            }}>重试加载</button>
          </div>}
          {task.clips.length === 0 ? <div className="empty-state"><StudioIcon name="video" /><h3>本次没有可用片段</h3>
            <p>可查看下方的转录结果，或选择其他视频新建任务。</p></div> :
            <div className="clip-list">
              {task.clips.map((clip, index) => {
                const range = getClipDisplayRange({
                  startTime: clip.start_time, endTime: clip.end_time, videoStartOffset: task.video_start_offset,
                  hasGeneratedClip: Boolean(clip.download_url),
                });
                return <Fragment key={clip.id}>
                  {clip.is_supplemental && !task.clips[index - 1]?.is_supplemental &&
                    <div className="section-heading"><h3>候选外片段</h3></div>}
                  <div className="clip-row" data-evidence={evidenceOpen && evidenceClipId === clip.id} id={'clip-' + clip.id}>
                    <label className="clip-select">
                      <input type="checkbox" aria-label={'选择片段 ' + clip.title} checked={Boolean(clip.is_selected)} disabled={savingSelection || exporting}
                        onChange={event => { void selectClips([clip.id], event.target.checked); }} />
                      <span className="time-range">{formatClipRange(range.startTime, range.endTime)}</span>
                    </label>
                    <div className="clip-info">
                      <strong>{clip.title}</strong>{clip.summary && <p>{clip.summary}</p>}
                      {Boolean(clip.evidence_ids?.length) && <a className="btn-quiet" href="#video-evidence" onClick={() => {
                        setEvidenceClipId(clip.id);
                        setEvidenceOpen(true);
                        requestAnimationFrame(() => document.getElementById('video-evidence')?.scrollIntoView({ block: 'start' }));
                      }}>查看片段证据</a>}
                      {archivedClips[clip.id] && <Link className="btn-quiet" to={'/assets/' + archivedClips[clip.id]}>查看已归档素材</Link>}
                      <details>
                        <summary>片段详情与编辑</summary>
                        <ClipCard clip={clip} videoStartOffset={task.video_start_offset} onSaved={updated => mergeClips([updated])} />
                      </details>
                    </div>
                  </div>
                </Fragment>;
              })}
            </div>}
        </section>
        <aside className="surface work-sidebar">
          <div className="section-heading"><h2>裁切与归档</h2><StudioIcon name="download" /></div>
          <div className="work-body form-stack">
            <p>已选 <strong>{selectedClips.length}</strong> 个片段。可下载成品或保存到素材中心。</p>
            {Boolean(task.skipped_supplemental_count) && <p className="muted">
              有 {task.skipped_supplemental_count} 段候选外时间没有转录文字，裁切时会跳过。
            </p>}
            <button className="btn-primary" disabled={!selectedClips.length || savingSelection || exporting || archiving} onClick={() => {
              setExportMessage('');
              setExportSession(value => value + 1);
              setExportOpen(true);
            }}>裁切并保存到素材中心</button>
            {archives.length > 0 && <ul className="form-stack" aria-live="polite">{archives.map(({ job, status, id, failed }) =>
              <li key={job.key} className="form-stack">
                <strong className="break-all">{job.filename}</strong><span className={failed ? 'form-error' : 'muted'}>{status}</span>
                <div className="button-row">
                  {id && <Link className="btn-quiet" to={'/assets/' + id}>查看素材</Link>}
                  {failed && <button className="btn-quiet" disabled={archiving} onClick={() => void saveArchives([job])}>重试归档</button>}
                  <button className="btn-quiet" onClick={() => downloadBlob(job.file, job.filename)}>本地下载</button>
                </div>
              </li>)}</ul>}
            {exportMessage && !exportOpen && <p role="status">{exportMessage}</p>}
            {selectedClips.length > 0 && !savingSelection && !exporting &&
              <Link className="btn-secondary" to={'/content/new?' + context.toString()}>用选中片段创作</Link>}
          </div>
        </aside>
      </div>}
      {canViewTranscript && <section className="surface work-panel">
        <div className="work-body">
          <details className="form-disclosure" onToggle={event => setTranscriptOpen(event.currentTarget.open)}>
            <summary>查看转录</summary>
            {transcriptError ? <div><p className="form-error" role="alert">{transcriptError}</p>
              <button className="btn-quiet" onClick={() => { setTranscriptError(''); setTranscriptReload(value => value + 1); }}>重新加载</button></div> :
              transcript ? transcript.length ? <ClipTranscript
                transcript={transcript} clips={task.clips} videoStartOffset={task.video_start_offset}
              /> : <p>没有可用的转录文本。</p> : <p role="status">正在读取转录…</p>}
          </details>
        </div>
      </section>}
      {ready && <LocalClipExportModal key={exportSession} open={exportOpen} taskFilename={task.video_filename} clipCount={selectedClips.length}
        exporting={exporting} exportMessage={exportMessage} progress={exportProgress}
        onClose={() => { if (!exporting) setExportOpen(false); }} onConfirm={exportClips} onCancelExport={() => clipExport.current?.abort()} />}
    </>
  );
}
