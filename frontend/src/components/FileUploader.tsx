import { useEffect, useRef, useState } from 'react';
import type { ChangeEvent, DragEvent } from 'react';
import { extractAudio, formatFileSize } from '../services/audioExtractor';
import { apiMessage, uploadAudio, type AnalysisMode, type TaskCreate } from '../services/api';
import { prepareVideoTask } from '../services/videoInputs';
import { classifyUploadFailure } from '../utils/uploadFlow';
import StudioIcon from './StudioIcon';

interface FileUploaderProps {
  disabled: boolean;
  onUploadStart: () => void;
  onProgress: (step: 'extracting' | 'uploading', progress: number | undefined, message: string) => void;
  onUploadSuccess: (payload: TaskCreate) => void;
  onUploadError: (message: string) => void;
  onUploadCancelled: (message: string) => void;
}

export default function FileUploader({ disabled, onUploadStart, onProgress, onUploadSuccess, onUploadError, onUploadCancelled }: FileUploaderProps) {
  const [dragging, setDragging] = useState(false);
  const [file, setFile] = useState<File>();
  const [mode, setMode] = useState<AnalysisMode>('multimodal');
  const [start, setStart] = useState('');
  const [end, setEnd] = useState('');
  const input = useRef<HTMLInputElement>(null);
  const active = useRef<AbortController | null>(null);
  const mounted = useRef(false);

  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; active.current?.abort(); };
  }, []);

  function choose(next: File | undefined) {
    if (disabled || !next) return;
    if (next.size === 0) {
      onUploadError('视频文件为空，请重新选择');
      return;
    }
    if (!next.type.startsWith('video/') && !/\.(mkv|flv|avi|wmv|mov|mp4|ts|m4v)$/i.test(next.name)) {
      onUploadError('请选择 MP4、MOV、MKV 等视频文件。');
      return;
    }
    setFile(next);
    setStart('');
    setEnd('');
  }

  function drop(event: DragEvent) {
    event.preventDefault();
    setDragging(false);
    choose(event.dataTransfer.files[0]);
  }

  function select(event: ChangeEvent<HTMLInputElement>) {
    choose(event.target.files?.[0]);
    event.target.value = '';
  }

  async function submit() {
    if (!file || active.current || disabled) return;
    const controller = new AbortController();
    active.current = controller;
    onUploadStart();
    try {
      if (mode !== 'audio_only') {
        const startMs = Math.round(Number(start) * 1000);
        const endMs = end === '' ? undefined : Math.round(Number(end) * 1000);
        if (!Number.isSafeInteger(startMs) || startMs < 0 ||
            (endMs !== undefined && (!Number.isSafeInteger(endMs) || endMs <= startMs))) {
          throw new Error('请输入有效的分析起止时间。');
        }
        const payload = await prepareVideoTask(file, mode, { startMs, endMs }, controller.signal, (phase, value, label) => {
          if (!controller.signal.aborted) onProgress(phase, value, label);
        });
        controller.signal.throwIfAborted();
        onUploadSuccess(payload);
        return;
      }
      const audio = await extractAudio(file, progress => {
        if (!controller.signal.aborted) onProgress('extracting', undefined, progress.message);
      }, controller.signal);
      if (!audio.videoDuration) throw new Error('无法识别视频时长，请检查原视频文件。');
      onProgress('uploading', 0, '正在上传 MP3 音频');
      const uploaded = await uploadAudio(audio.blob, audio.filename,
        progress => { if (!controller.signal.aborted) onProgress('uploading', progress, '正在上传 MP3 音频'); }, controller.signal);
      controller.signal.throwIfAborted();
      onUploadSuccess({
        video_filename: file.name, audio_upload_id: uploaded.upload_id,
        video_start_offset: audio.startOffset, video_duration: audio.videoDuration,
      });
    } catch (problem) {
      if (!mounted.current) return;
      const failure = classifyUploadFailure(problem);
      if (failure.kind === 'cancelled' || controller.signal.aborted) onUploadCancelled('已取消，可重新开始。');
      else onUploadError(apiMessage(problem, failure.message));
    } finally {
      active.current = null;
    }
  }

  return (
    <div className="form-stack">
      <div className={'upload-zone' + (dragging ? ' is-dragging' : '')} onDragOver={event => {
        event.preventDefault(); if (!disabled) setDragging(true);
      }} onDragLeave={event => {
        if (!(event.relatedTarget instanceof Node) || !event.currentTarget.contains(event.relatedTarget)) setDragging(false);
      }} onDrop={drop}>
        <StudioIcon name="upload" />
        <strong>{file?.name ?? '将本地视频拖到这里'}</strong>
        <p>{file ? formatFileSize(file.size) : '支持 MP4、MOV、MKV 等常见视频格式'}</p>
        <input ref={input} type="file" accept="video/*,.mkv,.flv,.avi,.wmv,.ts,.m4v" hidden onChange={select} disabled={disabled} />
        <button type="button" className="btn-secondary" onClick={() => input.current?.click()} disabled={disabled}>
          {file ? '更换视频' : '选择视频'}
        </button>
      </div>
      <label>分析模式
        <select value={mode} onChange={event => setMode(event.target.value as AnalysisMode)} disabled={disabled}>
          <option value="multimodal">多模态（语音与画面）</option>
          <option value="audio_only">仅语音</option>
          <option value="visual_only">仅画面</option>
        </select>
      </label>
      {mode !== 'audio_only' && <>
        <p className="muted">关键帧会交给视觉模型分析，供应商可能按图片和 Token 计费。</p>
        <div className="form-grid panel-enter">
          <label>开始秒数 <input type="number" min="0" step="0.001" placeholder="0" value={start} disabled={disabled}
            onChange={event => setStart(event.target.value)} /></label>
          <label>结束秒数 <input type="number" min="0" step="0.001" placeholder="视频结尾" value={end} disabled={disabled}
            onChange={event => setEnd(event.target.value)} /></label>
        </div>
      </>}
      <div className="button-row upload-actions">
        {disabled && active.current && <button type="button" className="btn-secondary" onClick={() => active.current?.abort()}>取消处理</button>}
        <button type="button" className="btn-primary" disabled={!file || disabled} onClick={submit}>创建分析任务</button>
      </div>
    </div>
  );
}
