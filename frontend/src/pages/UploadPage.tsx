import { useRef, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import FileUploader from '../components/FileUploader';
import StudioIcon from '../components/StudioIcon';
import { apiMessage, apiStatus, createTask, type TaskCreate } from '../services/api';
import { SCENE_MODE_OPTIONS, type SceneMode } from '../types/task';

type Status = 'idle' | 'extracting' | 'uploading' | 'creating';

export default function UploadPage() {
  const navigate = useNavigate();
  const [status, setStatus] = useState<Status>('idle');
  const [progress, setProgress] = useState(0);
  const [message, setMessage] = useState('');
  const [error, setError] = useState('');
  const [sceneMode, setSceneMode] = useState<SceneMode>('livestream');
  const [uncertain, setUncertain] = useState<TaskCreate>();
  const submitting = useRef(false);

  async function submit(payload: TaskCreate) {
    if (submitting.current) return;
    submitting.current = true;
    setStatus('creating');
    setError('');
    try {
      const task = await createTask(payload);
      navigate('/tasks/' + task.task_id);
    } catch (problem) {
      setUncertain(apiStatus(problem) === undefined || (apiStatus(problem) ?? 0) >= 500 ? payload : undefined);
      setError(apiMessage(problem, '任务创建失败，请重试。'));
      setStatus('idle');
      setMessage('');
    } finally {
      submitting.current = false;
    }
  }

  const busy = status !== 'idle';
  return (
    <>
      <Link className="back-link" to="/tasks"><StudioIcon name="back" />视频任务</Link>
      <header className="page-heading"><div><h1>新建视频任务</h1><p>原视频留在本机，只上传提取出的 MP3 音频。</p></div></header>
      <section className="surface editorial-form form-stack">
        <fieldset className="choice-list">
          <legend>视频场景</legend>
          <div className="scene-options">
            {SCENE_MODE_OPTIONS.map(scene => <label className="choice-row" key={scene.value}>
              <input type="radio" name="scene" value={scene.value} checked={sceneMode === scene.value} disabled={busy}
                onChange={() => setSceneMode(scene.value)} />
              <span>{scene.label}</span>
            </label>)}
          </div>
        </fieldset>
        <FileUploader disabled={busy} onUploadStart={() => {
          setError(''); setUncertain(undefined); setStatus('extracting'); setProgress(0); setMessage('正在准备本地裁切引擎');
        }} onProgress={(step, percent, label) => {
          setStatus(step); setProgress(percent); setMessage(label);
        }} onUploadSuccess={(file, uploadId, offset, duration) => {
          void submit({ video_filename: file.name, audio_upload_id: uploadId, video_start_offset: offset, video_duration: duration, scene_mode: sceneMode });
        }} onUploadError={label => {
          setError(label); setStatus('idle'); setMessage('');
        }} onUploadCancelled={label => {
          setStatus('idle'); setMessage(label);
        }} />
        {busy && <div className="upload-progress" role="status">
          <strong>{status === 'creating' ? '正在创建任务' : message}</strong>
          {status !== 'creating' && <progress max={100} value={progress} aria-label={status === 'extracting' ? '音频提取进度' : '音频上传进度'} />}
        </div>}
        {!busy && message && <p className="muted" role="status">{message}</p>}
        {error && <p className="form-error" role="alert">{error}</p>}
        {uncertain && !busy && <button className="btn-secondary" onClick={() => { void submit(uncertain); }}>用已上传音频重新提交</button>}
      </section>
    </>
  );
}
