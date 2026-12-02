import { useEffect, useId, useRef, useState, type FormEvent } from 'react';
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom';
import { ErrorState, LoadingSkeleton } from '../components/AsyncState';
import ConfirmDialog from '../components/ConfirmDialog';
import StudioDialog from '../components/StudioDialog';
import { useUnsavedChanges } from '../utils/useUnsavedChanges';
import StudioIcon from '../components/StudioIcon';
import AssetArticleMatches from '../components/AssetArticleMatches';
import api from '../services/api';
import {
  archiveFile, assetError, categoryName, folders, getAsset, getAssetUrl, listAssets, moveAssets,
  type Asset, type AssetDetail, type AssetFolder, type UploadJob,
} from '../services/assets';
import './AssetPage.css';

const input = 'text-sm';
const button = 'btn-secondary';
const primary = 'btn-primary';

type AssetView = 'names' | 'previews';

function folderPath(id: string | null, all: Map<string, AssetFolder>) {
  const path: AssetFolder[] = [];
  const seen = new Set<string>();
  while (id && !seen.has(id)) {
    const folder = all.get(id);
    if (!folder) break;
    path.unshift(folder);
    seen.add(id);
    id = folder.parent_id;
  }
  return path;
}

function assetLocation(folderId: string | null, assetId?: string) {
  const path = assetId ? '/assets/' + assetId : '/assets';
  return folderId ? path + '?' + new URLSearchParams({ folder: folderId }) : path;
}

function assetFilterLocation(folderId: string | null, assetId: string | undefined, params: URLSearchParams) {
  const query = new URLSearchParams(params);
  if (folderId) query.set('folder', folderId);
  else query.delete('folder');
  return (assetId ? '/assets/' + assetId : '/assets') + (query.size ? '?' + query : '');
}

function AssetThumbnail({ asset }: { asset: Asset }) {
  const container = useRef<HTMLSpanElement>(null);
  const [preview, setPreview] = useState<{ url: string } | 'unavailable'>();
  const video = asset.media_type === 'video';

  useEffect(() => {
    const target = container.current;
    if (!target) return;
    const controller = new AbortController();
    const load = () => {
      void getAssetUrl(asset.id, false, controller.signal).then((url) => {
        if (!controller.signal.aborted) setPreview({ url });
      }).catch(() => {
        if (!controller.signal.aborted) setPreview('unavailable');
      });
    };
    if (typeof IntersectionObserver === 'undefined') {
      load();
      return () => controller.abort();
    }
    const observer = new IntersectionObserver(([entry]) => {
      if (!entry?.isIntersecting) return;
      observer.disconnect();
      load();
    }, { rootMargin: '160px' });
    observer.observe(target);
    return () => { observer.disconnect(); controller.abort(); };
  }, [asset.id]);

  return <span ref={container} className={'relative grid aspect-[4/3] place-items-center overflow-hidden bg-slate-100 text-slate-600' + (!preview ? ' asset-preview-pending' : '')}>
    {preview === 'unavailable' ? <span className="grid justify-items-center gap-1 px-2 text-center text-xs">
      <StudioIcon name={video ? 'video' : 'assets'} />暂无法预览
    </span> : !preview ? <StudioIcon name={video ? 'video' : 'assets'} /> : video ? <>
      <video src={preview.url + '#t=0.01'} preload="metadata" muted playsInline crossOrigin="anonymous"
        aria-hidden="true" tabIndex={-1} className="asset-preview-media absolute inset-0 h-full w-full object-contain"
        onError={() => setPreview('unavailable')} />
      <span className="pointer-events-none absolute grid h-9 w-9 place-items-center rounded-full bg-slate-950/75 text-white"
        aria-hidden="true"><StudioIcon name="play" /></span>
    </> : <img src={preview.url} alt="" loading="lazy" decoding="async" crossOrigin="anonymous"
        className="asset-preview-media absolute inset-0 h-full w-full bg-slate-100 object-contain"
        onError={() => setPreview('unavailable')} />}
  </span>;
}

function AssetInspector({ asset, tree, returnTo, onChange, onRemoved }: {
  asset: AssetDetail; tree: Map<string, AssetFolder>; returnTo: string;
  onChange: () => void; onRemoved: () => void;
}) {
  const [preview, setPreview] = useState<{ url: string } | { error: string }>();
  const [previewAttempt, setPreviewAttempt] = useState(0);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [dirty, setDirty] = useState(false);
  const [notice, setNotice] = useState('');
  const [confirm, setConfirm] = useState<'trash' | 'close'>();
  useUnsavedChanges(dirty);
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
    if (busy) return;
    setError('');
    setNotice('');
    setBusy(true);
    try { await work(); return true; }
    catch (e) { setError(assetError(e)); return false; }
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
      setDirty(false);
      setNotice('素材信息已保存。');
      onChange();
    });
  }

  const task = asset.relations.find((relation) => relation.related_type === 'video_task');
  const clip = asset.relations.find((relation) => relation.related_type === 'clip');
  const workflow = asset.relations.find((relation) => relation.related_type === 'content_workflow');
  return <aside className="surface asset-inspector panel-enter space-y-4 p-5" aria-label="素材详情">
    <div className="flex items-start justify-between gap-4">
      <div className="min-w-0">
        <h2 className="break-words text-lg font-semibold">{asset.title || asset.filename}</h2>
        <p className="break-all text-sm text-slate-600">{asset.filename}</p>
      </div>
      <button type="button" className="btn-quiet shrink-0" onClick={() => {
        if (dirty) setConfirm('close');
        else navigate(returnTo);
      }}>关闭</button>
    </div>
    <div className="aspect-video overflow-hidden rounded-lg bg-slate-100">
      {!preview ? <p className="grid h-full place-items-center text-slate-600" role="status">正在加载预览…</p>
        : 'error' in preview ? <div className="flex h-full flex-col items-center justify-center gap-2 px-4 text-center">
          <p role="alert" className="text-sm text-slate-600">{preview.error}</p>
          <button type="button" className={button} onClick={retryPreview}>重试预览</button>
        </div>
          : asset.media_type === 'video' ?
            <video className="asset-preview-media h-full w-full" controls preload="metadata" crossOrigin="anonymous" src={preview.url} onError={previewFailed} />
            : <img className="asset-preview-media h-full w-full object-contain" crossOrigin="anonymous" src={preview.url} alt={asset.title || asset.filename} onError={previewFailed} />}
    </div>
    <div className="flex flex-wrap gap-2">
      <button className={button} disabled={busy} onClick={() => void action(async () => {
        const link = document.createElement('a');
        link.href = await getAssetUrl(asset.id, true);
        link.referrerPolicy = 'no-referrer';
        link.click();
        setNotice('已发起下载。');
      })}>下载文件</button>
    </div>
    {task && <Link className="block text-sm text-violet-700" to={'/tasks/' + task.related_id + (clip ? '#clip-' + clip.related_id : '')}>查看来源视频任务和片段</Link>}
    {workflow && <Link className="block text-sm text-violet-700" to={'/content/' + workflow.related_id}>查看来源文章及配图</Link>}
    <Link className="btn-secondary" to={'/content/new?asset=' + asset.id}>用作图文参考</Link>
    <form className="grid gap-3" onSubmit={save} onChange={() => { setDirty(true); setNotice(''); }}>
      <label className="grid gap-1 text-sm">标题<input className={input} name="title" defaultValue={asset.title} maxLength={200} /></label>
      <label className="grid gap-1 text-sm">描述<textarea className={input} name="description" defaultValue={asset.description} maxLength={2000} rows={2} /></label>
      <label className="grid gap-1 text-sm">标签<input className={input} name="tags" defaultValue={asset.tags.join('，')} placeholder="用逗号分隔" /></label>
      <label className="grid gap-1 text-sm">文件夹<select className={input} name="folder" defaultValue={asset.folder_id ?? ''}>
        <option value="">根目录</option>
        {Array.from(tree.values(), (folder) => <option key={folder.id} value={folder.id}>
          {folderPath(folder.id, tree).map((segment) => segment.name).join(' / ')}
        </option>)}
      </select></label>
      <div className="flex flex-wrap gap-2">
        <button className={primary} disabled={busy}>{busy ? '正在处理…' : '保存修改'}</button>
        <button type="button" className={button} disabled={busy} onClick={() => { setError(''); setConfirm('trash'); }}>移入回收站</button>
      </div>
    </form>
    {error && !confirm && <p role="alert" className="form-error">{error}</p>}
    <div role="status">{notice && <p className="inline-feedback">{notice}</p>}</div>
    <ConfirmDialog open={!!confirm} title={confirm === 'close' ? '放弃未保存的修改？' : '将这份素材移入回收站？'}
      confirmLabel={confirm === 'close' ? '放弃修改' : '移入回收站'} pending={busy} error={error}
      onClose={() => { setError(''); setConfirm(undefined); }} onConfirm={() => {
        if (confirm === 'close') { navigate(returnTo); return; }
        void action(async () => {
          await api.delete('/assets/' + asset.id);
          navigate(returnTo);
          onRemoved();
        });
      }} />
  </aside>;
}

export default function AssetPage() {
  const { assetId } = useParams();
  const [searchParams, setSearchParams] = useSearchParams();
  const folder = searchParams.get('folder') || null;
  const [listing, setListing] = useState<{
    key: string; scope: string; page: number; data?: Awaited<ReturnType<typeof listAssets>>; error?: string;
  }>();
  const [tree, setTree] = useState<AssetFolder[]>();
  const [folderError, setFolderError] = useState('');
  const [detail, setDetail] = useState<AssetDetail | null>(null);
  const [detailRefresh, setDetailRefresh] = useState(0);
  const [detailError, setDetailError] = useState<{ id: string; message: string }>();
  const keyword = searchParams.get('q') ?? '';
  const media = searchParams.get('type') ?? '';
  const tag = searchParams.get('tag') ?? '';
  const category = searchParams.get('category') ?? '';
  const [pageState, setPageState] = useState<{ scope: string; page: number }>();
  const [view, setView] = useState<AssetView>(() => sessionStorage.getItem('studio-asset-view') === 'previews' ? 'previews' : 'names');
  const [folderDelete, setFolderDelete] = useState(false);
  const [dialogBusy, setDialogBusy] = useState(false);
  const [dialogError, setDialogError] = useState('');
  const [textDialog, setTextDialog] = useState<{ title: string; label: string; save: (value: string) => Promise<unknown> }>();
  const [textValue, setTextValue] = useState('');
  const textDialogId = useId();
  const [notice, setNotice] = useState('');
  const [trash, setTrash] = useState(false);
  const [selection, setSelection] = useState<{ folder: string | null; ids: string[] }>();
  const [moveTarget, setMoveTarget] = useState<string>();
  const [moveBusy, setMoveBusy] = useState(false);
  const [moveError, setMoveError] = useState('');
  const [moved, setMoved] = useState<{ folderId: string | null; name: string; count: number }>();
  const [error, setError] = useState('');
  const [uploadStatus, setUploadStatus] = useState('');
  const [job, setJob] = useState<UploadJob | null>(null);
  const [uploading, setUploading] = useState(false);
  const [refresh, setRefresh] = useState(0);
  const navigate = useNavigate();
  const scope = JSON.stringify([trash, folder, keyword.trim(), tag.trim(), media, category]);
  const page = pageState?.scope === scope ? pageState.page : 1;
  const setPage = (next: number) => setPageState({ scope, page: next });
  const listingKey = JSON.stringify([scope, page, refresh]);
  const currentListing = listing?.key === listingKey ? listing : undefined;
  const visibleListing = currentListing?.data ?? (
    !currentListing && listing?.scope === scope && listing.page === page ? listing.data : undefined
  );
  const items = visibleListing?.items ?? [];
  const pagination = listing?.scope === scope ? listing.data : undefined;
  const pages = pagination ? Math.max(1, Math.ceil(pagination.total / pagination.page_size)) : 1;
  const selected = selection?.folder === folder ? selection.ids : [];
  function setSelected(ids: string[]) {
    setSelection({ folder, ids });
    if (!ids.length) closeMove();
  }
  const filtering = Boolean(keyword.trim() || tag.trim() || media || category);

  const reload = () => setRefresh((value) => value + 1);
  function retry() {
    setFolderError('');
    reload();
  }

  useEffect(() => {
    let active = true;
    folders().then((rows) => {
      if (active) { setTree(rows); setFolderError(''); }
    }).catch((e) => { if (active) setFolderError(assetError(e)); });
    return () => { active = false; };
  }, [refresh]);

  useEffect(() => {
    let active = true;
    const timer = window.setTimeout(() => {
      listAssets({ page, keyword: keyword.trim(), media_type: media || undefined, category: category || undefined,
        tags: tag.trim() || undefined, folder_id: folder ?? undefined, root_only: !folder && !filtering ? true : undefined }, trash).then((data) => {
        if (!active) return;
        const last = Math.max(1, Math.ceil(data.total / data.page_size));
        if (page > last) setPageState({ scope, page: last });
        else setListing({ key: listingKey, scope, page, data });
      }).catch((e) => { if (active) setListing({ key: listingKey, scope, page, error: assetError(e) }); });
    }, 180);
    return () => { active = false; window.clearTimeout(timer); };
  }, [page, keyword, media, category, tag, folder, trash, filtering, scope, listingKey]);

  useEffect(() => {
    let active = true;
    if (assetId) {
      getAsset(assetId).then((value) => {
        if (active) { setDetail(value); setDetailError(undefined); }
      }).catch((e) => {
        if (active) { setDetail(null); setDetailError({ id: assetId, message: assetError(e) }); }
      });
    }
    return () => { active = false; };
  }, [assetId, detailRefresh]);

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
      navigate(assetLocation(next.folderId ?? null, result.id));
      reload();
    } catch (e) {
      setUploadStatus('归档失败');
      setError(assetError(e));
    } finally {
      setUploading(false);
    }
  }

  const folderIndex = new Map(tree?.map((item) => [item.id, item]));
  const path = folderPath(folder, folderIndex);
  const currentFolder = folder ? folderIndex.get(folder) : undefined;
  const children = tree?.filter((item) => item.parent_id === folder) ?? [];
  const folderName = (id: string | null) => folderPath(id, folderIndex).map((item) => item.name).join(' / ');
  const showFolders = !trash && !filtering;
  const articleQuery = !trash && !folder && !tag.trim() && !media && !category ? keyword.trim() : '';
  const thumbnails = !trash && view === 'previews';
  const heading = trash ? '回收站' : filtering ? '筛选结果' : folder ? '当前目录素材' : '未归档素材';
  const returnTo = assetFilterLocation(folder, undefined, searchParams);

  function updateFilter(key: string, value: string) {
    const next = new URLSearchParams(searchParams);
    if (value) next.set(key, value);
    else next.delete(key);
    setPageState(undefined);
    setSearchParams(next, { replace: true });
  }

  function clearFilters() {
    setPageState(undefined);
    setSearchParams(folder ? { folder } : {}, { replace: true });
  }

  function openTextDialog(title: string, label: string, initial: string, save: (value: string) => Promise<unknown>) {
    setDialogError('');
    setTextValue(initial);
    setTextDialog({ title, label, save });
  }

  async function submitDialog(work: () => Promise<unknown>, message: string) {
    if (dialogBusy) return;
    setDialogBusy(true);
    setDialogError('');
    setNotice('');
    try {
      await work();
      setTextDialog(undefined);
      setFolderDelete(false);
      setNotice(message);
      reload();
    } catch (error) {
      setDialogError(assetError(error));
    } finally {
      setDialogBusy(false);
    }
  }

  function closeMove() {
    setMoveTarget(undefined);
    setMoveError('');
  }

  function changeFolder() {
    setPageState(undefined);
    setSelection(undefined);
    setMoved(undefined);
    closeMove();
    setError('');
    setNotice('');
  }

  async function submitMove(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!moveTarget || !selected.length || selected.length > 100 || moveBusy) return;
    const folderId = moveTarget === 'root' ? null : moveTarget;
    const name = folderName(folderId) || '根目录';
    setMoveBusy(true);
    setMoveError('');
    setMoved(undefined);
    try {
      await moveAssets(selected, folderId);
      setSelected([]);
      setMoved({ folderId, name, count: selected.length });
      reload();
    } catch (error) {
      setMoveError(assetError(error));
    } finally {
      setMoveBusy(false);
    }
  }

  return <div className="space-y-5">
    <header className="page-heading">
      <div><h1 className="text-3xl font-bold">素材中心</h1><p className="muted">管理视频成品、文章配图和参考素材</p></div>
      <label className={'upload-trigger ' + primary + (uploading ? ' opacity-50' : ' cursor-pointer')}>
        {uploading ? '正在上传…' : '上传素材'}<input type="file" className="sr-only" disabled={uploading} accept="video/mp4,image/png,image/jpeg,image/webp"
          onChange={(event) => {
            const file = event.target.files?.[0];
            if (file) void upload({ file, filename: file.name, key: crypto.randomUUID(), folderId: trash ? undefined : folder ?? undefined });
            event.target.value = '';
          }} />
      </label>
    </header>
    <div className="flex flex-wrap items-center gap-2">
      <button className={button + ' aria-pressed:bg-violet-100'} aria-pressed={!trash} onClick={() => {
        setTrash(false); setPageState(undefined); setSelected([]);
      }}>素材库</button>
      <button className={button + ' aria-pressed:bg-violet-100'} aria-pressed={trash} onClick={() => {
        setTrash(true);
        setPageState(undefined);
        setSelected([]);
        setMoved(undefined);
        if (assetId) navigate(returnTo);
      }}>回收站</button>
      {uploadStatus && <span className="text-sm text-slate-600" role="status">{uploadStatus}</span>}
      {job && !uploading && <button className={button} onClick={() => void upload(job)}>重试上传</button>}
      {job?.uploadId && !uploading && <button className={button} onClick={() => void action(async () => {
        await api.delete('/assets/uploads/' + job.uploadId);
        setJob(null);
        setUploadStatus('已取消上传');
      })}>取消上传</button>}
    </div>
    {error && <p role="alert" className="form-error">{error}</p>}
    {notice && <p role="status" className="inline-feedback">{notice}</p>}
    <div className={'grid gap-5 ' + (assetId ? 'lg:grid-cols-[1.4fr_1fr]' : '')}>
      <section className="asset-browser min-w-0 space-y-5" aria-label={trash ? '回收站素材' : '素材库浏览'}>
        {!trash && <>
          <nav aria-label="文件夹路径">
            <ol className="flex min-w-0 flex-wrap items-center gap-x-1 gap-y-1 text-sm">
              <li>{folder ? <Link to="/assets" onClick={changeFolder}
                className="inline-flex min-h-9 items-center gap-2 rounded-md px-2 font-medium text-violet-800 hover:bg-violet-100">
                <StudioIcon name="folder" />根目录
              </Link> : <span aria-current="location" className="inline-flex min-h-9 items-center gap-2 px-2 font-semibold">
                <StudioIcon name="folder" />根目录
              </span>}</li>
              {path.map((segment) => <li key={segment.id} className="flex min-w-0 max-w-full items-center gap-1 [&>svg]:h-4 [&>svg]:w-4 [&>svg]:shrink-0 [&>svg]:text-slate-500">
                <StudioIcon name="chevron" />
                {segment.id === folder ? <span aria-current="location" className="break-all px-2 py-2 font-semibold">{segment.name}</span> :
                  <Link to={assetLocation(segment.id)} onClick={changeFolder}
                    className="break-all rounded-md px-2 py-2 font-medium text-violet-800 hover:bg-violet-100">{segment.name}</Link>}
              </li>)}
            </ol>
          </nav>
          <div className={'grid grid-cols-2 gap-2 ' + (assetId ? 'xl:grid-cols-[1.6fr_1fr_1fr_1fr]' : 'lg:grid-cols-[1.6fr_1fr_1fr_1fr]')}>
            <input className={input} aria-label={folder ? '搜索当前目录素材' : '搜索全部素材'}
              placeholder={folder ? '搜索当前目录' : '搜索素材与文章'} value={keyword} onChange={(e) => updateFilter('q', e.target.value)} />
            <input className={input} aria-label="按标签筛选" placeholder="标签" value={tag} onChange={(e) => updateFilter('tag', e.target.value)} />
            <select aria-label="素材类型" className={input} value={media} onChange={(e) => updateFilter('type', e.target.value)}>
              <option value="">所有类型</option><option value="video">视频</option><option value="image">图片</option>
            </select>
            <select aria-label="素材分类" className={input} value={category} onChange={(e) => updateFilter('category', e.target.value)}>
              <option value="">所有分类</option>{Object.entries(categoryName).map(([id, label]) => <option key={id} value={id}>{label}</option>)}
            </select>
          </div>
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div className="flex min-w-0 flex-wrap items-center gap-2">
              <button className={button} disabled={Boolean(folder && !currentFolder)} onClick={() => {
                openTextDialog('新建文件夹', '文件夹名称', '', name => api.post('/folders', { name, parent_id: folder }));
              }}>新建文件夹</button>
              {currentFolder && <>
                <button className={button} onClick={() => {
                  openTextDialog('重命名文件夹', '新名称', currentFolder.name, name => api.patch('/folders/' + folder, { name }));
                }}>重命名文件夹</button>
                <div className="min-w-0 max-w-full sm:max-w-64">
                  <select className={input} aria-label="移动当前文件夹" value="" onChange={(e) => {
                    const parent = e.target.value;
                    if (parent) void action(() => api.patch('/folders/' + folder, { parent_id: parent === 'root' ? null : parent }));
                  }}>
                    <option value="">移动当前文件夹</option>
                    {currentFolder.parent_id && <option value="root">移到根目录</option>}
                    {tree?.filter((item) => item.id !== currentFolder.parent_id
                      && !folderPath(item.id, folderIndex).some((part) => part.id === folder)).map((item) =>
                      <option key={item.id} value={item.id}>{folderName(item.id)}</option>)}
                  </select>
                </div>
                <button className={button} onClick={() => {
                  setDialogError('');
                  setFolderDelete(true);
                }}>删除空文件夹</button>
              </>}
            </div>
            <fieldset className="inline-flex max-w-full gap-0.5 rounded-lg border border-slate-200 bg-white p-1">
              <legend className="sr-only">素材显示方式</legend>
              {(['names', 'previews'] as const).map((mode) => <label key={mode} className="min-w-0 cursor-pointer">
                <input type="radio" name="asset-view" value={mode} className="peer sr-only" checked={view === mode} onChange={() => { setView(mode); sessionStorage.setItem('studio-asset-view', mode); }} />
                <span className="asset-view-option flex min-h-9 items-center gap-1.5 whitespace-nowrap rounded-md px-2.5 text-sm font-medium hover:bg-slate-100 peer-checked:bg-violet-100 peer-checked:text-violet-900 peer-focus-visible:outline peer-focus-visible:outline-2 peer-focus-visible:outline-offset-2 peer-focus-visible:outline-violet-700 [&>svg]:h-4 [&>svg]:w-4">
                  <StudioIcon name={mode === 'names' ? 'list' : 'grid'} />
                  {mode === 'names' ? '名称列表' : '缩略预览'}
                </span>
              </label>)}
            </fieldset>
          </div>
          {folderError ? <div className="flex flex-wrap items-center gap-2" role="alert">
            <p className="form-error">文件夹加载失败：{folderError}</p><button className={button} onClick={retry}>重新加载</button>
          </div> : showFolders && (!tree ? <p role="status" className="text-sm text-slate-600">正在加载文件夹…</p> :
            children.length > 0 && <section aria-label="文件夹">
              <h2 className="mb-2.5 font-semibold">{folder ? '子文件夹' : '文件夹'}</h2>
              <ul className="asset-folder-grid">
                {children.map((child) => <li key={child.id} className="min-w-0">
                  <Link to={assetLocation(child.id)} onClick={changeFolder}
                    className="surface asset-folder-link flex h-full min-h-16 items-center gap-3 px-3.5 py-2.5 text-sm font-semibold hover:border-violet-300 hover:bg-violet-50">
                    <span className="grid h-9 w-9 shrink-0 place-items-center rounded-md bg-violet-100 text-violet-800">
                      <StudioIcon name="folder" />
                    </span>
                    <span className="min-w-0 flex-1 [overflow-wrap:anywhere]">{child.name}</span>
                    <span className="shrink-0 text-slate-500 [&>svg]:h-4 [&>svg]:w-4"><StudioIcon name="chevron" /></span>
                  </Link>
                </li>)}
              </ul>
            </section>)}
          {moved && <div role="status" className="surface flex flex-wrap items-center gap-x-3 gap-y-1 px-3 py-2.5 text-sm">
            <span className="[overflow-wrap:anywhere]">已将 {moved.count} 项素材移到「{moved.name}」</span>
            <Link className="font-medium text-violet-800 hover:underline" to={assetLocation(moved.folderId)} onClick={changeFolder}>查看目标文件夹</Link>
          </div>}
          {selected.length > 0 && <div className="surface space-y-3 p-3" aria-label="所选素材操作" role="group">
            <div className="flex flex-wrap items-center gap-2">
              <span className="mr-1 text-sm font-semibold">已选 {selected.length} 项</span>
              <button className={primary} type="button" aria-expanded={moveTarget !== undefined}
                disabled={!tree || moveBusy || selected.length > 100}
                onClick={() => moveTarget === undefined ? setMoveTarget('') : closeMove()}>移动所选素材</button>
              {(['添加', '移除'] as const).map((mode) => <button key={mode} className={button} disabled={moveBusy} onClick={() => {
                openTextDialog('批量' + mode + '标签', '标签', '', async value => {
                  await api.post('/assets/batch-tags', { asset_ids: selected, [mode === '添加' ? 'add_tags' : 'remove_tags']: [value] });
                  setSelected([]);
                });
              }}>批量{mode}标签</button>)}
              {selected.length > 100 && <p className="text-sm text-slate-600">每次最多移动 100 项，请减少勾选。</p>}
            </div>
            {moveTarget !== undefined && <form onSubmit={submitMove} className="panel-enter space-y-2 border-t border-slate-200 pt-3">
              <div className="flex flex-wrap items-end gap-2">
                <label className="grid min-w-0 max-w-full flex-1 basis-56 gap-1.5 text-sm sm:max-w-sm">
                  目标文件夹
                  <select className={input} autoFocus disabled={moveBusy} value={moveTarget}
                    onChange={(event) => { setMoveTarget(event.target.value); setMoveError(''); }}>
                    <option value="">请选择文件夹</option>
                    {(folder || filtering) && <option value="root">根目录（未归档素材）</option>}
                    {tree?.filter((item) => item.id !== folder).map((item) =>
                      <option key={item.id} value={item.id}>{folderName(item.id)}</option>)}
                  </select>
                </label>
                <button className={primary} disabled={!moveTarget || moveBusy || selected.length > 100}>
                  {moveBusy ? '移动中…' : '确认移动'}
                </button>
                <button className={button} type="button" disabled={moveBusy} onClick={closeMove}>取消</button>
              </div>
              {moveError && <p role="alert" className="form-error">{moveError}</p>}
            </form>}
          </div>}
        </>}
        {(!currentListing || currentListing.error || items.length > 0 || filtering || trash || (tree && children.length === 0)) &&
          <section aria-label={heading} className="space-y-2.5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2 className="font-semibold">{heading}</h2>
              {!trash && filtering && <button type="button" className="btn-quiet" onClick={clearFilters}>清除筛选</button>}
            </div>
            {!currentListing && visibleListing && <p role="status" className="inline-feedback">正在更新素材…</p>}
            {!currentListing && !visibleListing ? <div className="surface"><LoadingSkeleton variant="list" label="正在加载素材…" /></div> :
              currentListing?.error ? <div className="surface"><ErrorState message={currentListing.error} onRetry={retry} /></div> : items.length === 0 ?
                <p className="surface px-4 py-6 text-sm text-slate-600">
                  {trash ? '回收站为空。' : filtering ? '没有匹配的图片或视频。' : folder ? '这个文件夹暂无素材。' : '根目录暂无素材。'}
                </p> :
                <ul className={thumbnails ? 'asset-preview-grid' : 'surface divide-y divide-slate-200'}>
                  {items.map((item) => {
                    const title = item.title || item.filename;
                    const selectionControl = !trash && <input type="checkbox" aria-label={'选择 ' + title}
                      checked={selected.includes(item.id)} disabled={moveBusy}
                      onChange={(e) => setSelected(e.target.checked ? [...selected, item.id] : selected.filter((id) => id !== item.id))} />;
                    const location = assetFilterLocation(folder, item.id, searchParams);
                    const current = assetId === item.id ? 'page' : undefined;
                    const matchingFolder = filtering && !folder && !trash ? folderName(item.folder_id) : '';
                    if (thumbnails) return <li key={item.id}
                      className="surface asset-item relative min-w-0 hover:border-violet-300 data-[selected=true]:border-violet-500"
                      data-selected={selected.includes(item.id)}>
                      <Link to={location} aria-current={current}
                        className="group block h-full overflow-hidden rounded-[inherit]">
                        <AssetThumbnail asset={item} />
                        <div className="px-3 py-2.5 pr-10">
                          <h3 title={title} className="line-clamp-2 text-sm font-medium group-hover:underline">{title}</h3>
                          {matchingFolder && <p title={matchingFolder} className="mt-0.5 truncate text-xs text-slate-600">{matchingFolder}</p>}
                        </div>
                      </Link>
                      <label className="absolute bottom-0 right-0 grid h-10 w-10 cursor-pointer place-items-center">{selectionControl}</label>
                    </li>;
                    return <li key={item.id} className="asset-item flex items-center gap-3 px-4 py-3" data-selected={selected.includes(item.id)}>
                      {selectionControl}
                      <div className="min-w-0 flex-1">
                        {trash ? <p>{title}</p> : <Link to={location} aria-current={current}
                          className="block truncate font-medium text-violet-800 hover:underline" title={title}>{title}</Link>}
                        <p className="truncate text-xs text-slate-600">{categoryName[item.category]} · {(item.size_bytes / 1024).toFixed(1)} KB
                          {matchingFolder && ' · ' + matchingFolder}{item.tags.length > 0 && ' · ' + item.tags.join('、')}</p>
                      </div>
                      {trash && <button className={button} onClick={() => void action(() => api.post('/assets/' + item.id + '/restore'))}>恢复</button>}
                    </li>;
                  })}
                </ul>}
            {pages > 1 && <nav className="flex items-center gap-2" aria-label="素材分页">
              <button className={button} disabled={page <= 1 || !currentListing} onClick={() => setPage(page - 1)}>上一页</button>
              <span className="tabular text-sm text-slate-600">{page} / {pages}</span>
              <button className={button} disabled={page >= pages || !currentListing} onClick={() => setPage(page + 1)}>下一页</button>
            </nav>}
          </section>}
        {articleQuery && <AssetArticleMatches key={articleQuery} keyword={articleQuery} />}
      </section>
      {assetId && (detail?.id === assetId ? <AssetInspector key={assetId + ':' + (detail.folder_id ?? '')}
        asset={detail} tree={folderIndex} returnTo={returnTo} onRemoved={reload}
        onChange={() => { reload(); setDetailRefresh(value => value + 1); }} /> :
        <aside className="surface">{detailError?.id === assetId ? <ErrorState message={detailError.message}
          onRetry={() => { setDetailError(undefined); setDetailRefresh(value => value + 1); }} />
          : <LoadingSkeleton label="加载素材详情中…" />}</aside>)}
    </div>
    <ConfirmDialog open={folderDelete} title="删除这个空文件夹？" confirmLabel="删除文件夹"
      pending={dialogBusy} error={dialogError} onClose={() => setFolderDelete(false)}
      onConfirm={() => void submitDialog(async () => {
        if (!currentFolder) return;
        await api.delete('/folders/' + currentFolder.id);
        changeFolder();
        navigate(assetLocation(currentFolder.parent_id));
      }, '文件夹已删除。')} />
    <StudioDialog open={!!textDialog} labelledBy={textDialogId} locked={dialogBusy} onClose={() => setTextDialog(undefined)}>
      <form className="dialog-panel form-stack" onSubmit={event => {
        event.preventDefault();
        if (textDialog && textValue.trim()) void submitDialog(() => textDialog.save(textValue.trim()), '操作已保存。');
      }}>
        <h2 id={textDialogId}>{textDialog?.title}</h2>
        <label>{textDialog?.label}<input value={textValue} onChange={event => setTextValue(event.target.value)}
          autoFocus required disabled={dialogBusy} /></label>
        {dialogError && <p className="form-error" role="alert">{dialogError}</p>}
        <div className="button-row">
          <button className={button} type="button" disabled={dialogBusy} onClick={() => setTextDialog(undefined)}>取消</button>
          <button className={primary} disabled={dialogBusy || !textValue.trim()}>{dialogBusy ? '正在保存…' : '保存'}</button>
        </div>
      </form>
    </StudioDialog>
  </div>;
}
