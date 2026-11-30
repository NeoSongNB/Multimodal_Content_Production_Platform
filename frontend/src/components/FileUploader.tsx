import { useEffect, useRef, useState } from 'react';
import type { ChangeEvent, DragEvent } from 'react';
import { extractAudio, formatFileSize } from '../services/audioExtractor';
import { uploadAudio } from '../services/api';
import { classifyUploadFailure } from '../utils/uploadFlow';
import StudioIcon from './StudioIcon';

interface FileUploaderProps {
  disabled: boolean;
  onUploadStart: () => void;
  onProgress: (step: 'extracting' | 'uploading', progress: number, message: string) => void;
  onUploadSuccess: (file: File, uploadId: string, startOffset: number, videoDuration: number) => void;
  onUploadError: (message: string) => void;
  onUploadCancelled: (message: string) => void;
}

export default function FileUploader({ disabled, onUploadStart, onProgress, onUploadSuccess, onUploadError, onUploadCancelled }: FileUploaderProps) {
  const [dragging, setDragging] = useState(false);
  const [file, setFile] = useState<File>();
  const input = useRef<HTMLInputElement>(null);
  const active = useRef<AbortController | null>(null);
  const mounted = useRef(false);

  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; active.current?.abort(); };
  }, []);

  function choose(next: File | undefined) {
    if (disabled || !next) return;
    if (!next.type.startsWith('video/') && !/\.(mkv|flv|avi|wmv|mov|mp4|ts|m4v)$/i.test(next.name)) {
      onUploadError('请选择 MP4、MOV、MKV 等视频文件。');
      return;
    }
    setFile(next);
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
      const audio = await extractAudio(file, progress => {
        if (!controller.signal.aborted) onProgress('extracting', Math.round(progress.ratio * 100), progress.message);
      }, controller.signal);
      if (!audio.videoDuration) throw new Error('无法识别视频时长，请检查原视频文件。');
      onProgress('uploading', 0, '正在上传 MP3 音频');
      const uploaded = await uploadAudio(audio.blob, audio.filename,
        progress => { if (!controller.signal.aborted) onProgress('uploading', progress, '正在上传 MP3 音频'); }, controller.signal);
      controller.signal.throwIfAborted();
      onUploadSuccess(file, uploaded.upload_id, audio.startOffset, audio.videoDuration);
    } catch (problem) {
      if (!mounted.current) return;
      const failure = classifyUploadFailure(problem);
      if (failure.kind === 'cancelled' || controller.signal.aborted) onUploadCancelled('已取消，可重新开始。');
      else onUploadError(failure.message);
    } finally {
      active.current = null;
    }
  }

  return (
    <div className="form-stack">
      <div className={'upload-zone' + (dragging ? ' is-dragging' : '')} onDragOver={event => {
        event.preventDefault(); if (!disabled) setDragging(true);
      }} onDragLeave={() => setDragging(false)} onDrop={drop}>
        <StudioIcon name="upload" />
        <strong>{file?.name ?? '将本地视频拖到这里'}</strong>
        <p>{file ? formatFileSize(file.size) : '支持 MP4、MOV、MKV 等常见视频格式'}</p>
        <input ref={input} type="file" accept="video/*,.mkv,.flv,.avi,.wmv,.ts,.m4v" hidden onChange={select} disabled={disabled} />
        <button type="button" className="btn-secondary" onClick={() => input.current?.click()} disabled={disabled}>
          {file ? '更换视频' : '选择视频'}
        </button>
      </div>
      <div className="button-row upload-actions">
        {disabled && active.current && <button type="button" className="btn-secondary" onClick={() => active.current?.abort()}>取消处理</button>}
        <button type="button" className="btn-primary" disabled={!file || disabled} onClick={submit}>提取音频并创建任务</button>
      </div>
    </div>
  );
}
