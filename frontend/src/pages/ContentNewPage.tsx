import { useEffect, useMemo, useRef, useState, type FormEvent } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import { useUnsavedChanges } from '../utils/useUnsavedChanges';
import ConfirmDialog from '../components/ConfirmDialog';
import StudioIcon from '../components/StudioIcon';
import ReferenceAssets from '../components/ReferenceAssets';
import { apiMessage } from '../services/api';
import type { ContentInput } from '../types/content';
import { referenceInput, REFERENCE_ASSET_LIMIT, REFERENCE_CLIP_LIMIT, type ReferenceItem } from '../utils/referenceSelection';
import { contentApi as service } from '../services/contentApi';

export default function ContentNewPage() {
  const [search] = useSearchParams();
  const navigate = useNavigate();
  const initial = useMemo(() => ({
    taskId: search.get('task') ?? '',
    clipIds: [...new Set(search.getAll('clip'))].slice(0, REFERENCE_CLIP_LIMIT),
    assetIds: [...new Set(search.getAll('asset'))].slice(0, REFERENCE_ASSET_LIMIT),
  }), [search]);
  const [references, setReferences] = useState<ReferenceItem[]>([]);
  const [hydrating, setHydrating] = useState(Boolean(initial.clipIds.length || initial.assetIds.length));
  const [addingFolder, setAddingFolder] = useState(false);
  const [busy, setBusy] = useState(false);
  const [dirty, setDirty] = useState(false);
  const [confirmLeave, setConfirmLeave] = useState(false);
  useUnsavedChanges(dirty);
  const [error, setError] = useState('');
  const attempt = useRef<{ fingerprint: string; key: string } | null>(null);
  const submission = useRef<AbortController | null>(null);

  useEffect(() => () => submission.current?.abort(), []);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (submission.current || hydrating || addingFolder) return;
    const data = new FormData(event.currentTarget);
    const input: ContentInput = {
      topic_direction: String(data.get('direction')).trim(),
      topic_count: Number(data.get('topics') ?? 5),
      article_length: { min_words: Number(data.get('min') ?? 800), max_words: Number(data.get('max') ?? 1200) },
      target_platform: String(data.get('platform') ?? '').trim() || undefined,
      article_tone: String(data.get('tone') ?? '').trim() || undefined,
      ...referenceInput(references),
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
      <Link className="back-link" to="/content" onClick={event => {
        if (dirty && !event.ctrlKey && !event.metaKey && !event.shiftKey && !event.altKey) {
          event.preventDefault();
          setConfirmLeave(true);
        }
      }}><StudioIcon name="back" />工作流列表</Link>
      <header className="page-heading"><div><h1>新建图文</h1><p>填写选题方向，按需添加参考素材。</p></div></header>
      <form className="surface editorial-form form-stack" onSubmit={submit} onChange={() => setDirty(true)} aria-busy={busy}>
        <label>选题方向<textarea name="direction" rows={4} maxLength={300} required aria-describedby={error ? 'content-create-error' : undefined} placeholder="例如：把一场产品直播拆成三条可以独立发布的内容" /></label>
        <details className="form-disclosure">
          <summary>创作设置</summary>
          <div className="form-grid">
            <label>目标平台<input name="platform" maxLength={50} defaultValue="小红书" /></label>
            <label>文章语气<input name="tone" maxLength={200} placeholder="例如：实用、口语化" /></label>
            <label>候选数量<input name="topics" type="number" min={1} step={1} max={12} defaultValue={5} required /></label>
            <label>最少字数<input name="min" type="number" min={1} max={4000} step={1} defaultValue={800} required /></label>
            <label>最多字数<input name="max" type="number" min={1} max={4000} step={1} defaultValue={1200} required /></label>
          </div>
        </details>
        <ReferenceAssets initial={initial} selection={references} onChange={selection => {
          setReferences(selection);
          if (!hydrating) setDirty(true);
        }}
          hydrating={hydrating} onHydrated={setHydrating} addingFolder={addingFolder} onFolderPending={setAddingFolder} />
        {error && <p id="content-create-error" role="alert" className="form-error panel-enter">{error}</p>}
        <div className="form-actions"><button type="button" className="btn-secondary" onClick={() => {
          if (dirty) setConfirmLeave(true);
          else navigate('/content');
        }}>取消</button>
          <button className="btn-primary" disabled={busy || hydrating || addingFolder}>{busy ? '正在创建…' : '生成候选选题'}</button></div>
      </form>
      <ConfirmDialog open={confirmLeave} title="放弃这份未提交的图文草稿？" confirmLabel="放弃草稿"
        onClose={() => setConfirmLeave(false)} onConfirm={() => navigate('/content')} />
    </>
  );
}
