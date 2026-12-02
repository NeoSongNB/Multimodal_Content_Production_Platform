import { useEffect, useState } from 'react';
import { ErrorState, LoadingSkeleton } from './AsyncState';
import { apiMessage, authenticatedFetch, getVideoContext } from '../services/api';
import type { VideoContextPage } from '../types/task';
import { formatClipTime } from '../utils/clipTime';

const modalityLabel = { asr: '语音', ocr: '画面文字', vlm: '视觉理解' };

export default function VideoEvidencePanel({ taskId, clipId }: { taskId: string; clipId?: string }) {
  const [page, setPage] = useState(1);
  const [data, setData] = useState<VideoContextPage>();
  const [error, setError] = useState('');
  const [attempt, setAttempt] = useState(0);
  const [preview, setPreview] = useState<string>();
  const [imageUrl, setImageUrl] = useState<string>();
  const [previewError, setPreviewError] = useState('');

  useEffect(() => {
    const controller = new AbortController();
    void getVideoContext(taskId, page, controller.signal, clipId).then(result => {
      if (!controller.signal.aborted) { setData(result); setError(''); }
    }).catch(problem => {
      if (!controller.signal.aborted) setError(apiMessage(problem, '无法读取时间轴证据。'));
    });
    return () => controller.abort();
  }, [taskId, page, clipId, attempt]);

  useEffect(() => {
    if (!preview) return;
    const controller = new AbortController();
    let url: string | undefined;
    void authenticatedFetch('/video-tasks/' + taskId + '/frames/' + preview, { signal: controller.signal }).then(async response => {
      if (!response.ok) throw new Error('关键帧不可用。');
      const blob = await response.blob();
      if (!controller.signal.aborted) {
        url = URL.createObjectURL(blob);
        setImageUrl(url);
      }
    }).catch(problem => {
      if (!controller.signal.aborted) setPreviewError(apiMessage(problem, '预览失败。'));
    });
    return () => { controller.abort(); if (url) URL.revokeObjectURL(url); };
  }, [taskId, preview]);

  if (error) return <ErrorState message={error} onRetry={() => { setError(''); setAttempt(value => value + 1); }} />;
  if (!data) return <LoadingSkeleton variant="list" label="正在加载时间轴证据…" />;
  const loading = data.page !== page;
  if (!data.total) return <p className="muted">所选范围没有可查看的时间轴证据。</p>;
  const pages = Math.ceil(data.total / data.page_size);
  return <div className="form-stack">
    {data.items.map(window => <details key={window.start_ms} className="transcript-group">
      <summary className="tabular">{formatClipTime(window.start_ms / 1000, true)} – {formatClipTime(window.end_ms / 1000, true)}</summary>
      <ul className="space-y-3 mt-3">
        {[...window.transcript, ...window.visual_evidence].sort((a, b) => a.start_ms - b.start_ms).map(item => <li key={item.id}>
          <p><strong>{modalityLabel[item.modality]}</strong> · <span className="tabular">{formatClipTime(item.start_ms / 1000, true)}</span></p>
          <p>{item.description || item.text}{item.certainty === 'inferred' && '（由多帧推断）'}</p>
          {item.frame_id && <button className="btn-quiet" aria-expanded={preview === item.frame_id} onClick={() => {
            setImageUrl(undefined);
            setPreviewError('');
            setPreview(preview === item.frame_id ? undefined : item.frame_id);
          }}>{preview === item.frame_id ? '收起关键帧' : '查看关键帧'}</button>}
          {item.frame_id && preview === item.frame_id && (
            imageUrl ? <img className="asset-preview-media rounded-lg max-h-64 object-contain" src={imageUrl} alt="视频关键帧" /> :
              <p className={previewError ? 'form-error' : 'muted'} role={previewError ? 'alert' : 'status'}>{previewError || '正在加载关键帧…'}</p>
          )}
        </li>)}
      </ul>
    </details>)}
    {loading && <p className="inline-feedback" role="status">正在更新时间轴…</p>}
    {pages > 1 && <div className="button-row">
      <button className="btn-quiet" disabled={page <= 1 || loading} onClick={() => setPage(page - 1)}>上一页</button>
      <span className="tabular">{data.page} / {pages}</span>
      <button className="btn-quiet" disabled={page >= pages || loading} onClick={() => setPage(page + 1)}>下一页</button>
    </div>}
  </div>;
}
