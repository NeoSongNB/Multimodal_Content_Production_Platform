import { useEffect, useRef, useState, type FormEvent } from 'react';
import StudioIcon from './StudioIcon';
import { useUnsavedChanges } from '../utils/useUnsavedChanges';
import type { TaskClip } from '../types/task';
import { formatClipTime, getClipDisplayRange } from '../utils/clipTime';
import { saveClip } from '../services/api';

export type ClipItemProps = TaskClip;

interface ClipCardProps {
  clip: ClipItemProps;
  videoStartOffset?: number;
  onSaved?: (clip: TaskClip) => void;
}

export default function ClipCard({
  clip,
  videoStartOffset = 0,
  onSaved,
}: ClipCardProps) {
  const displayRange = getClipDisplayRange({
    startTime: clip.start_time,
    endTime: clip.end_time,
    videoStartOffset,
    hasGeneratedClip: Boolean(clip.download_url),
  });
  const copyableTimeRange =
    `${formatClipTime(displayRange.startTime)} - ${formatClipTime(displayRange.endTime)}`;

  const [editing, setEditing] = useState(false);
  const [saving, setSaving] = useState(false);
  const [dirty, setDirty] = useState(false);
  useUnsavedChanges(editing && dirty);
  const [copied, setCopied] = useState(false);
  const [notice, setNotice] = useState('');
  const [preview, setPreview] = useState(false);
  const copyTimer = useRef<ReturnType<typeof setTimeout>>(undefined);

  useEffect(() => () => clearTimeout(copyTimer.current), []);

  async function copyRange() {
    try {
      await navigator.clipboard.writeText(copyableTimeRange);
      clearTimeout(copyTimer.current);
      setCopied(true);
      setNotice('已复制片段时间。');
      copyTimer.current = setTimeout(() => { setCopied(false); setNotice(''); }, 1800);
    } catch {
      clearTimeout(copyTimer.current);
      setCopied(false);
      setNotice('无法复制，请手动选中并复制时间。');
    }
  }
  const [editError, setEditError] = useState('');

  async function submitClip(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (saving) return;
    const fields = new FormData(event.currentTarget);
    setSaving(true);
    setEditError('');
    try {
      const updated = await saveClip(clip.id, {
        title: String(fields.get('title')).trim(),
        tags: String(fields.get('tags')).split(/[,，]/).map(tag => tag.trim()).filter(Boolean),
      });
      onSaved?.(updated);
      setEditing(false);
      setDirty(false);
      setNotice('片段已保存。');
    } catch {
      setEditError('保存失败，请检查输入后重试');
    } finally {
      setSaving(false);
    }
  }

  // 生成星级，最高 10 分
  const starsArray = Array(5).fill(0);
  const scoreTo5 = Math.round(clip.virality_score / 2);

  return (
    <div className="glass-card flex flex-col h-full overflow-hidden">
      <div className="px-4 py-2 border-b border-slate-200">
        <button type="button" className="text-sm text-indigo-700" aria-expanded={editing} onClick={() => { setDirty(false); setEditing(!editing); }} disabled={saving}>
          {editing ? '取消编辑' : '编辑片段'}
        </button>
        {!!clip.tags?.length && <p className="text-xs text-slate-700 mt-1">{clip.tags.join(' · ')}</p>}
        {editing && (
          <form onSubmit={submitClip} onChange={() => setDirty(true)} className="panel-enter flex flex-col gap-2 mt-2">
            <label>标题<input name="title" defaultValue={clip.title} required maxLength={200} className="block w-full bg-slate-100 rounded px-2" /></label>
            <label>标签（逗号分隔）<input name="tags" defaultValue={clip.tags?.join(', ')} className="block w-full bg-slate-100 rounded px-2" /></label>
            {editError && <p role="alert">{editError}</p>}
            <button className="btn-primary" disabled={saving}>{saving ? '正在保存…' : '保存片段'}</button>
          </form>
        )}
      </div>
      {/* 顶部标识：优先展示时间 */}
      <div className="bg-slate-100 px-4 py-3 border-b border-slate-200 font-medium flex justify-between items-center">
        <div className="flex items-center gap-3 overflow-hidden">
          <span className="w-6 h-6 rounded bg-violet-500/20 text-indigo-700 flex items-center justify-center text-xs shrink-0 border border-violet-500/30">
            #{clip.clip_index}
          </span>
          <div className="flex items-center gap-2 overflow-hidden">
            <span className="text-base font-mono text-slate-900 font-bold tracking-tight truncate">
              {formatClipTime(displayRange.startTime)} → {formatClipTime(displayRange.endTime)}
            </span>
            <button type="button" aria-label="复制时间" title="复制时间" onClick={() => void copyRange()}
              className="btn-quiet shrink-0">
              <StudioIcon name={copied ? 'check' : 'copy'} />
            </button>
          </div>
        </div>
        <span className="text-xs text-indigo-700 whitespace-nowrap font-mono bg-violet-500/10 border border-violet-500/20 px-2 py-0.5 rounded ml-2 shrink-0">
          {formatClipTime(clip.duration)}
        </span>
      </div>

      <div className="p-5 flex-1 flex flex-col">
        {/* 标题 */}
        <div className="mb-4">
          <h4 className="text-lg font-bold text-slate-900 leading-snug">{clip.title}</h4>
        </div>

        {/* 数据面板 */}
        <div className="flex gap-4 mb-4">
          <div className="flex-1 bg-slate-50 rounded-lg p-3 border border-slate-200">
            <div className="text-xs text-slate-600 mb-1">内容分类</div>
            <div className="text-sm font-medium text-emerald-700">{clip.clip_type}</div>
          </div>
          {!clip.is_supplemental && <div className="flex-1 bg-slate-50 rounded-lg p-3 border border-slate-200">
            <div className="text-xs text-slate-600 mb-1">
              {clip.modalities?.length ? '推荐评分（0–10）' : '爆款指数 (1-10)'}
            </div>
            <div className="flex items-center gap-1">
              <span className="text-sm font-bold text-amber-700 mr-1">{clip.virality_score}</span>
              <div className="flex gap-0.5">
                {starsArray.map((_, i) => (
                  <svg key={i} className={`w-3 h-3 ${i < scoreTo5 ? 'text-amber-700' : 'text-slate-700'}`} fill="currentColor" viewBox="0 0 20 20">
                    <path d="M9.049 2.927c.3-.921 1.603-.921 1.902 0l1.07 3.292a1 1 0 00.95.69h3.462c.969 0 1.371 1.24.588 1.81l-2.8 2.034a1 1 0 00-.364 1.118l1.07 3.292c.3.921-.755 1.688-1.54 1.118l-2.8-2.034a1 1 0 00-1.175 0l-2.8 2.034c-.784.57-1.838-.197-1.539-1.118l1.07-3.292a1 1 0 00-.364-1.118L2.98 8.72c-.783-.57-.38-1.81.588-1.81h3.461a1 1 0 00.951-.69l1.07-3.292z" />
                  </svg>
                ))}
              </div>
            </div>
          </div>}
        </div>

        {/* 摘要 */}
        <div className="mb-4 flex-1">
          <p className="text-sm text-slate-700 leading-relaxed">
            {clip.summary}
          </p>
          {clip.recommendation_reason && <p className="muted">{clip.recommendation_reason}</p>}
          {Boolean(clip.modalities?.length) && <p className="muted">
            {clip.modalities?.map(modality => ({ asr: '语音', ocr: '画面文字', vlm: '视觉理解' })[modality]).join(' · ')}
          </p>}
        </div>

        {/* 操作区 */}
        <div className="space-y-2">
          <p role="status" className="muted">{notice}</p>
          {clip.download_url && <>
            <button className="btn-secondary" type="button" aria-expanded={preview} onClick={() => setPreview(value => !value)}>
              {preview ? '关闭片段预览' : '预览片段'}
            </button>
            {preview && <video className="panel-enter w-full bg-slate-100 rounded-md aspect-video"
              controls preload="metadata" src={clip.download_url} aria-label={clip.title}
              onError={() => setNotice('无法播放此片段，可尝试下载后查看。')} />}
          </>}
          {clip.download_url ? (
            <a
              href={clip.download_url}
              target="_blank"
              rel="noreferrer"
              className="w-full flex items-center justify-center gap-2 py-2.5 rounded-xl bg-violet-600 hover:bg-violet-500 transition-colors text-white text-sm font-medium"
            >
              <svg className="w-4 h-4" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M4 16v1a3 3 0 003 3h10a3 3 0 003-3v-1m-4-4l-4 4m0 0l-4-4m4 4V4" />
              </svg>
              下载切片
            </a>
          ) : (
            <button type="button" onClick={() => void copyRange()} className="btn-secondary w-full">
              <StudioIcon name={copied ? 'check' : 'copy'} />
              {copied ? '已复制时间' : '一键复制时间，去剪映中裁切'}
            </button>
          )}
        </div>
      </div>
    </div>
  );
}
