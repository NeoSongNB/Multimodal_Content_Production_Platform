import { useEffect, useState, type FormEvent } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import api from '../services/api';
import {
  archiveFile, assetError, categoryName, folders, getAsset, getAssetUrl, listAssets,
  type Asset, type AssetDetail, type AssetFolder, type UploadJob,
} from '../services/assets';

const input = 'text-sm';
const button = 'btn-secondary';
const primary = 'btn-primary';

function folderLabel(folder: AssetFolder, all: AssetFolder[]): string {
  const parent = all.find((item) => item.id === folder.parent_id);
  return parent ? folderLabel(parent, all) + ' / ' + folder.name : folder.name;
}

function AssetInspector({ asset, tree, onChange }: { asset: AssetDetail; tree: AssetFolder[]; onChange: () => void }) {
  const [preview, setPreview] = useState<{ url: string } | { error: string }>();
  const [previewAttempt, setPreviewAttempt] = useState(0);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const navigate = useNavigate();

  useEffect(() => {
    const controller = new AbortController();
    void getAssetUrl(asset.id, false, controller.signal).then((url) => {
      if (!controller.signal.aborted) setPreview({ url });
    }).catch((e) => {
      if (!controller.signal.aborted) setPreview({ error: assetError(e) });
    });
    return () => controller.abort();
  }, [asset.id, previewAttempt]);

  function retryPreview() {
    setPreview(undefined);
    setPreviewAttempt((attempt) => attempt + 1);
  }

  function previewFailed() {
    setPreview({ error: '预览加载失败，请重试。' });
  }

  async function action(work: () => Promise<unknown>) {
    setError('');
    setBusy(true);
    try { await work(); }
    catch (e) { setError(assetError(e)); }
    finally { setBusy(false); }
  }

  function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    void action(async () => {
      await api.patch('/assets/' + asset.id, {
        title: data.get('title'), description: data.get('description'),
        tags: String(data.get('tags')).split(/[，,]/).map((tag) => tag.trim()).filter(Boolean),
        folder_id: data.get('folder') || null,
      });
      onChange();
    });
  }

  const task = asset.relations.find((relation) => relation.related_type === 'video_task');
  const clip = asset.relations.find((relation) => relation.related_type === 'clip');
  const workflow = asset.relations.find((relation) => relation.related_type === 'content_workflow');
  return <aside className="surface space-y-4 p-5">
    <div className="flex items-start justify-between gap-4">
      <div className="min-w-0">
        <h2 className="break-words text-lg font-semibold">{asset.title || asset.filename}</h2>
        <p className="break-all text-sm text-slate-400">{asset.filename}</p>
      </div>
      <Link to="/assets" className="shrink-0 text-sm text-violet-700">关闭</Link>
    </div>
    <div className="aspect-video overflow-hidden rounded-lg bg-slate-100">
      {!preview ? <p className="grid h-full place-items-center text-slate-600" role="status">正在加载预览…</p>
        : 'error' in preview ? <div className="flex h-full flex-col items-center justify-center gap-2 px-4 text-center">
          <p role="alert" className="text-sm text-slate-600">{preview.error}</p>
          <button type="button" className={button} onClick={retryPreview}>重试预览</button>
        </div>
          : asset.media_type === 'video' ?
            <video className="h-full w-full" controls preload="metadata" crossOrigin="anonymous" src={preview.url} onError={previewFailed} />
            : <img className="h-full w-full object-contain" crossOrigin="anonymous" src={preview.url} alt={asset.title || asset.filename} onError={previewFailed} />}
    </div>
    <div className="flex flex-wrap gap-2">
      <button className={button} disabled={busy} onClick={() => void action(async () => {
        const link = document.createElement('a');
        link.href = await getAssetUrl(asset.id, true);
        link.referrerPolicy = 'no-referrer';
        link.click();
      })}>下载文件</button>
    </div>
    {task && <Link className="block text-sm text-violet-700" to={'/tasks/' + task.related_id + (clip ? '#clip-' + clip.related_id : '')}>查看来源视频任务和片段</Link>}
    {workflow && <Link className="block text-sm text-violet-700" to={'/content/' + workflow.related_id}>查看来源文章及配图</Link>}
    <Link className="btn-secondary" to={'/content/new?asset=' + asset.id}>用作图文参考</Link>
    <form className="grid gap-3" onSubmit={save}>
      <label className="grid gap-1 text-sm">标题<input className={input} name="title" defaultValue={asset.title} maxLength={200} /></label>
      <label className="grid gap-1 text-sm">描述<textarea className={input} name="description" defaultValue={asset.description} maxLength={2000} rows={2} /></label>
      <label className="grid gap-1 text-sm">标签<input className={input} name="tags" defaultValue={asset.tags.join('，')} placeholder="用逗号分隔" /></label>
      <label className="grid gap-1 text-sm">文件夹<select className={input} name="folder" defaultValue={asset.folder_id ?? ''}>
        <option value="">根目录</option>
        {tree.map((folder) => <option key={folder.id} value={folder.id}>{folderLabel(folder, tree)}</option>)}
      </select></label>
      <div className="flex flex-wrap gap-2">
        <button className={primary} disabled={busy}>保存修改</button>
        <button type="button" className={button} disabled={busy} onClick={() => {
          if (window.confirm('将这份素材移入回收站？')) void action(async () => {
            await api.delete('/assets/' + asset.id);
            navigate('/assets');
            onChange();
          });
        }}>移入回收站</button>
      </div>
    </form>
    {error && <p role="alert" className="form-error">{error}</p>}
  </aside>;
}

export default function AssetPage() {
  const { assetId } = useParams();
  const [items, setItems] = useState<Asset[]>([]);
  const [tree, setTree] = useState<AssetFolder[]>([]);
  const [detail, setDetail] = useState<AssetDetail | null>(null);
  const [detailError, setDetailError] = useState('');
  const [keyword, setKeyword] = useState('');
  const [media, setMedia] = useState('');
  const [tag, setTag] = useState('');
  const [category, setCategory] = useState('');
  const [folder, setFolder] = useState('');
  const [page, setPage] = useState(1);
  const [pages, setPages] = useState(1);
  const [trash, setTrash] = useState(false);
  const [selected, setSelected] = useState<string[]>([]);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(true);
  const [uploadStatus, setUploadStatus] = useState('');
  const [job, setJob] = useState<UploadJob | null>(null);
  const [uploading, setUploading] = useState(false);
  const [refresh, setRefresh] = useState(0);
  const navigate = useNavigate();

  const reload = () => setRefresh((value) => value + 1);

  useEffect(() => {
    let active = true;
    folders().then((rows) => { if (active) setTree(rows); })
      .catch((e) => { if (active) setError(assetError(e)); });
    return () => { active = false; };
  }, [refresh]);

  useEffect(() => {
    let active = true;
    const timer = window.setTimeout(() => {
      setLoading(true);
      listAssets({ page, keyword, media_type: media || undefined, category: category || undefined,
        tags: tag.trim() || undefined, folder_id: folder || undefined }, trash).then((data) => {
        if (!active) return;
        const last = Math.max(1, Math.ceil(data.total / data.page_size));
        setPages(last);
        if (page > last) setPage(last);
        setItems(data.items);
      }).catch((e) => { if (active) setError(assetError(e)); })
        .finally(() => { if (active) setLoading(false); });
    }, 180);
    return () => { active = false; window.clearTimeout(timer); };
  }, [page, keyword, media, category, tag, folder, trash, refresh]);

  useEffect(() => {
    let active = true;
    if (assetId) {
      getAsset(assetId).then((value) => {
        if (active) { setDetail(value); setDetailError(''); }
      }).catch((e) => {
        if (active) { setDetail(null); setDetailError(assetError(e)); }
      });
    }
    return () => { active = false; };
  }, [assetId, refresh]);

  async function action(work: () => Promise<unknown>) {
    setError('');
    try { await work(); reload(); }
    catch (e) { setError(assetError(e)); }
  }

  async function upload(next: UploadJob) {
    setJob(next);
    setUploading(true);
    setError('');
    try {
      const result = await archiveFile(next, setUploadStatus);
      setUploadStatus('已归档');
      setJob(null);
      setTrash(false);
      navigate('/assets/' + result.id);
      reload();
    } catch (e) {
      setUploadStatus('归档失败');
      setError(assetError(e));
    } finally {
      setUploading(false);
    }
  }

  const currentFolder = tree.find((item) => item.id === folder);
  return <div className="space-y-5">
    <header className="page-heading">
      <div><h1 className="text-3xl font-bold">素材中心</h1><p className="muted">管理视频成品、文章配图和参考素材</p></div>
      <label className={primary + (uploading ? ' opacity-50' : ' cursor-pointer')}>
        上传素材<input type="file" className="sr-only" disabled={uploading} accept="video/mp4,image/png,image/jpeg,image/webp"
          onChange={(event) => {
            const file = event.target.files?.[0];
            if (file) void upload({ file, filename: file.name, key: crypto.randomUUID(), folderId: folder || undefined });
            event.target.value = '';
          }} />
      </label>
    </header>
    <div className="flex flex-wrap items-center gap-2" aria-live="polite">
      <button className={button + ' aria-pressed:bg-violet-100'} aria-pressed={!trash} onClick={() => { setTrash(false); setPage(1); setSelected([]); }}>素材库</button>
      <button className={button + ' aria-pressed:bg-violet-100'} aria-pressed={trash} onClick={() => { setTrash(true); setPage(1); setSelected([]); navigate('/assets'); }}>回收站</button>
      {uploadStatus && <span className="text-sm text-slate-600">{uploadStatus}</span>}
      {job && !uploading && <button className={button} onClick={() => void upload(job)}>重试上传</button>}
      {job?.uploadId && !uploading && <button className={button} onClick={() => void action(async () => {
        await api.delete('/assets/uploads/' + job.uploadId);
        setJob(null);
        setUploadStatus('已取消上传');
      })}>取消上传</button>}
    </div>
    {error && <p role="alert" className="form-error">{error}</p>}
    <div className={'grid gap-5 ' + (assetId ? 'lg:grid-cols-[1.4fr_1fr]' : '')}>
      <section className="min-w-0 space-y-3" aria-label={trash ? '回收站素材' : '素材列表'}>
        {!trash && <>
          <div className={'grid grid-cols-2 gap-2 ' + (assetId ? 'sm:grid-cols-3' : 'xl:grid-cols-[1.7fr_1fr_1fr_1fr_1.2fr]')}>
            <input className={input} aria-label="搜索素材" placeholder="搜索文件名、标题或描述" value={keyword} onChange={(e) => { setKeyword(e.target.value); setPage(1); }} />
            <input className={input + ' w-28'} aria-label="按标签筛选" placeholder="标签" value={tag} onChange={(e) => { setTag(e.target.value); setPage(1); }} />
            <select aria-label="素材类型" className={input} value={media} onChange={(e) => { setMedia(e.target.value); setPage(1); }}>
              <option value="">所有类型</option><option value="video">视频</option><option value="image">图片</option>
            </select>
            <select aria-label="素材分类" className={input} value={category} onChange={(e) => { setCategory(e.target.value); setPage(1); }}>
              <option value="">所有分类</option>{Object.entries(categoryName).map(([id, label]) => <option key={id} value={id}>{label}</option>)}
            </select>
            <select aria-label="文件夹" className={input} value={folder} onChange={(e) => { setFolder(e.target.value); setPage(1); }}>
              <option value="">所有文件夹</option>{tree.map((item) => <option key={item.id} value={item.id}>{folderLabel(item, tree)}</option>)}
            </select>
          </div>
          <div className="flex flex-wrap gap-2">
            <button className={button} onClick={() => {
              const name = window.prompt('文件夹名称');
              if (name?.trim()) void action(async () => api.post('/folders', { name, parent_id: folder || null }));
            }}>新建文件夹</button>
            {currentFolder && <>
              <button className={button} onClick={() => {
                const name = window.prompt('新名称', currentFolder.name);
                if (name?.trim()) void action(() => api.patch('/folders/' + folder, { name }));
              }}>重命名文件夹</button>
              <select className={input} aria-label="移动文件夹" value="" onChange={(e) => {
                const parent = e.target.value;
                if (parent) void action(() => api.patch('/folders/' + folder, { parent_id: parent === 'root' ? null : parent }));
              }}><option value="">移动文件夹</option><option value="root">移到根目录</option>{tree.filter((item) => item.id !== folder).map((item) => <option key={item.id} value={item.id}>{folderLabel(item, tree)}</option>)}</select>
              <button className={button} onClick={() => {
                if (window.confirm('删除这个空文件夹？')) void action(async () => { await api.delete('/folders/' + folder); setFolder(''); });
              }}>删除空文件夹</button>
            </>}
            {selected.length > 0 && (['添加', '移除'] as const).map((mode) => <button key={mode} className={button} onClick={() => {
              const value = window.prompt(mode + '标签');
              if (value?.trim()) void action(async () => {
                await api.post('/assets/batch-tags', { asset_ids: selected, [mode === '添加' ? 'add_tags' : 'remove_tags']: [value] });
                setSelected([]);
              });
            }}>批量{mode}标签（{selected.length}）</button>)}
          </div>
        </>}
        {loading ? <p role="status" className="py-8 text-sm text-slate-400">加载素材中...</p> : items.length === 0 ?
          <p className="rounded-xl border border-dashed border-slate-300 bg-white p-8 text-sm text-slate-600">{trash ? '回收站为空' : '没有符合条件的素材。可以上传文件，或调整筛选条件。'}</p> :
          <ul className="surface divide-y divide-slate-200 overflow-hidden">
            {items.map((item) => <li key={item.id} className="flex items-center gap-3 px-4 py-3">
              {!trash && <input type="checkbox" aria-label={'选择 ' + (item.title || item.filename)} checked={selected.includes(item.id)}
                onChange={(e) => setSelected(e.target.checked ? [...selected, item.id] : selected.filter((id) => id !== item.id))} />}
              <div className="min-w-0 flex-1">
                {trash ? <p>{item.title || item.filename}</p> : <Link to={'/assets/' + item.id} aria-current={assetId === item.id ? 'page' : undefined} className="block truncate font-medium text-violet-800 hover:underline">{item.title || item.filename}</Link>}
                <p className="truncate text-xs text-slate-600">{categoryName[item.category]} · {(item.size_bytes / 1024).toFixed(1)} KB{item.tags.length ? ' · ' + item.tags.join('、') : ''}</p>
              </div>
              {trash && <button className={button} onClick={() => void action(() => api.post('/assets/' + item.id + '/restore'))}>恢复</button>}
            </li>)}
          </ul>}
        <nav className="flex items-center gap-2" aria-label="素材分页">
          <button className={button} disabled={page <= 1} onClick={() => setPage(page - 1)}>上一页</button>
          <span className="text-sm text-slate-400">{page} / {pages}</span>
          <button className={button} disabled={page >= pages} onClick={() => setPage(page + 1)}>下一页</button>
        </nav>
      </section>
      {assetId && (detail?.id === assetId ? <AssetInspector key={assetId} asset={detail} tree={tree} onChange={reload} /> :
        <p role="status" className="text-sm text-slate-400">{detailError || '加载素材详情中...'}</p>)}
    </div>
  </div>;
}
