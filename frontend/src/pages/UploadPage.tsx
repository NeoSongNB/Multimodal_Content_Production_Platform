import { useRef, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import FileUploader from '../components/FileUploader';
import ProgressIndicator from '../components/ProgressIndicator';
import StudioIcon from '../components/StudioIcon';
import { apiMessage, apiStatus, createTask, type TaskCreate } from '../services/api';

type Status = 'idle' | 'extracting' | 'uploading' | 'creating';

export default function UploadPage() {
  const navigate = useNavigate();
  const [status, setStatus] = useState<Status>('idle');
  const [progress, setProgress] = useState<number>();
  const [message, setMessage] = useState('');
  const [error, setError] = useState('');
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
      <header className="page-heading"><div><h1>新建视频任务</h1><p>原视频留在本机。按分析模式上传 MP3 音频、关键帧或两者。</p></div></header>
      <section className="surface editorial-form form-stack">
        <FileUploader disabled={busy} onUploadStart={() => {
          setError(''); setUncertain(undefined); setStatus('extracting'); setProgress(undefined); setMessage('正在准备本地裁切引擎');
        }} onProgress={(step, percent, label) => {
          setStatus(step); setProgress(percent); setMessage(label);
        }} onUploadSuccess={payload => {
          void submit(payload);
        }} onUploadError={label => {
          setError(label); setStatus('idle'); setMessage('');
        }} onUploadCancelled={label => {
          setStatus('idle'); setMessage(label);
        }} />
        {busy && <div className="upload-progress panel-enter">
          <strong role="status">{status === 'creating' ? '正在创建任务' : message}</strong>
          {status === 'uploading' && progress !== undefined && <span className="tabular">{progress}%</span>}
          {status !== 'creating' && <ProgressIndicator value={progress} label={status === 'extracting' ? '本地预处理进度' : '分析输入上传进度'} />}
        </div>}
        {!busy && message && <p className="muted" role="status">{message}</p>}
        {error && <p className="form-error" role="alert">{error}</p>}
        {uncertain && !busy && <button className="btn-secondary" onClick={() => { void submit(uncertain); }}>用已上传的输入重新提交</button>}
      </section>
    </>
  );
}
