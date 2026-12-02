import { useEffect, useState } from 'react';
import { apiMessage, getClips, getTasks } from '../services/api';
import { assetError, categoryName, folders, getAsset, listAssets, type Asset, type AssetFolder } from '../services/assets';
import type { TaskClip, TaskListItem } from '../types/task';
import { formatClipTime } from '../utils/clipTime';
import { mergeReferences, referenceKey, REFERENCE_ASSET_LIMIT, REFERENCE_CLIP_LIMIT, type ReferenceItem } from '../utils/referenceSelection';

export interface InitialReferences {
  taskId: string;
  clipIds: string[];
  assetIds: string[];
}

interface PickerProps {
  initial: InitialReferences;
  selection: ReferenceItem[];
  onChange: (items: ReferenceItem[]) => void;
  hydrating: boolean;
  onHydrated: (loading: boolean) => void;
  addingFolder: boolean;
  onFolderPending: (loading: boolean) => void;
}

function fileReference(item: Asset, sourceClipId = item.source_clip_id): ReferenceItem {
  return { kind: 'asset', id: item.id, title: item.title || item.filename, detail: categoryName[item.category], sourceClipId };
}

function clipReference(clip: TaskClip, taskId: string): ReferenceItem {
  return {
    kind: 'clip', id: clip.id, title: clip.title, taskId,
    detail: formatClipTime(clip.start_time) + ' – ' + formatClipTime(clip.end_time),
  };
}

function folderOptions(items: AssetFolder[]) {
  const byId = new Map(items.map(folder => [folder.id, folder]));
  return items.map(folder => {
    const names = [folder.name];
    const seen = new Set([folder.id]);
    let parent = folder.parent_id ? byId.get(folder.parent_id) : undefined;
    while (parent && !seen.has(parent.id)) {
      names.unshift(parent.name);
      seen.add(parent.id);
      parent = parent.parent_id ? byId.get(parent.parent_id) : undefined;
    }
    return { id: folder.id, label: names.join(' / ') };
  }).sort((a, b) => a.label.localeCompare(b.label, 'zh-CN'));
}

export default function ReferenceAssets({
  initial, selection, onChange, hydrating, onHydrated, addingFolder, onFolderPending,
}: PickerProps) {
  const [open, setOpen] = useState(Boolean(initial.clipIds.length || initial.assetIds.length));
  const [scope, setScope] = useState(() => initial.taskId ? 'task:' + initial.taskId : '');
  const [directory, setDirectory] = useState<AssetFolder[]>([]);
  const [tasks, setTasks] = useState<TaskListItem[]>([]);
  const [taskPage, setTaskPage] = useState(1);
  const [moreTasks, setMoreTasks] = useState(false);
  const [sourceError, setSourceError] = useState('');
  const [prefillMessage, setPrefillMessage] = useState('');
  const [keyword, setKeyword] = useState('');
  const [page, setPage] = useState(1);
  const [results, setResults] = useState<ReferenceItem[]>([]);
  const [more, setMore] = useState(false);
  const [status, setStatus] = useState('');
  const [message, setMessage] = useState('');
  const taskId = scope.startsWith('task:') ? scope.slice(5) : '';
  const folderId = scope.startsWith('folder:') ? scope.slice(7) : '';
  const selected = new Set(selection.map(referenceKey));
  const assetCount = selection.filter(item => item.kind === 'asset').length;
  const clipCount = selection.length - assetCount;

  useEffect(() => {
    if (!initial.clipIds.length && !initial.assetIds.length) return;
    let active = true;
    const clips = initial.taskId && initial.clipIds.length
      ? getClips(initial.taskId).then(items => {
        const clipsById = new Map(items.map(clip => [clip.id, clip]));
        return initial.clipIds.flatMap(id => {
          const clip = clipsById.get(id);
          return clip ? [clipReference(clip, initial.taskId)] : [];
        });
      })
      : Promise.resolve([]);
    const assets = initial.assetIds.map(async id => {
      const item = await getAsset(id);
      if (item.status !== 'active') return null;
      const source = item.relations.find(relation => relation.related_type === 'clip' && relation.relation_type === 'derived_from');
      return fileReference(item, source?.related_id ?? item.source_clip_id);
    });
    void Promise.allSettled([clips, ...assets]).then(([clipResult, ...assetResults]) => {
      if (!active) return;
      const clipItems = clipResult.status === 'fulfilled' ? clipResult.value : [];
      const assetItems = assetResults.flatMap(result => result.status === 'fulfilled' && result.value ? [result.value] : []);
      onChange(mergeReferences([], [...clipItems, ...assetItems]) ?? []);
      if (clipItems.length + assetItems.length < initial.clipIds.length + initial.assetIds.length) {
        setPrefillMessage('部分预选素材已不可用，请重新勾选。');
      }
      onHydrated(false);
    });
    return () => { active = false; };
  }, [initial, onChange, onHydrated]);

  useEffect(() => {
    if (!open) return;
    let active = true;
    void folders().then(items => { if (active) setDirectory(items); })
      .catch(() => { if (active) setSourceError('暂时无法读取素材文件夹。'); });
    return () => { active = false; };
  }, [open]);

  useEffect(() => {
    if (!open) return;
    let active = true;
    void getTasks(taskPage).then(data => {
      if (!active) return;
      setTasks(current => [...new Map([...current, ...data.items.filter(task => task.status === 'completed')]
        .map(task => [task.id, task])).values()]);
      setMoreTasks(taskPage * data.page_size < data.total);
    }).catch(() => { if (active) setSourceError('暂时无法读取视频任务。'); });
    return () => { active = false; };
  }, [open, taskPage]);

  const assetKeyword = taskId ? '' : keyword;
  useEffect(() => {
    if (!open || hydrating) return;
    let active = true;
    const timer = window.setTimeout(() => {
      setStatus('正在加载素材…');
      const request = taskId
        ? getClips(taskId).then(items => ({ items: items.map(clip => clipReference(clip, taskId)), more: false }))
        : listAssets({
          keyword: assetKeyword, page, page_size: 8, folder_id: folderId || undefined,
          include_subfolders: Boolean(folderId), include_clip_source: true,
        }).then(data => ({ items: data.items.map(item => fileReference(item)), more: page * data.page_size < data.total }));
      void request.then(data => {
        if (!active) return;
        setResults(data.items);
        setMore(data.more);
        setStatus('');
      }).catch(error => {
        if (active) setStatus(apiMessage(error, '暂时无法读取参考素材。'));
      });
    }, taskId ? 0 : 180);
    return () => { active = false; window.clearTimeout(timer); };
  }, [open, hydrating, taskId, folderId, assetKeyword, page]);

  function setReferences(items: ReferenceItem[]) {
    const next = mergeReferences(selection, items);
    if (!next) return false;
    onChange(next);
    return true;
  }

  function toggle(item: ReferenceItem, checked: boolean) {
    setMessage('');
    if (!checked) {
      const key = referenceKey(item);
      onChange(selection.filter(entry => referenceKey(entry) !== key));
      return;
    }
    if (!setReferences([item])) {
      setMessage(item.kind === 'asset' ? '最多选择 12 个素材文件。' : '最多选择 20 个视频片段方案。');
    }
  }

  async function addFolder() {
    if (!folderId || addingFolder) return;
    onFolderPending(true);
    setMessage('');
    try {
      const data = await listAssets({
        folder_id: folderId, include_subfolders: true, include_clip_source: true,
        page_size: REFERENCE_ASSET_LIMIT,
      });
      if (!data.total) setMessage('该文件夹没有可选文件。');
      else if (data.total > data.items.length || !setReferences(data.items.map(item => fileReference(item)))) {
        setMessage('选中整个文件夹会超过 12 个素材文件的上限，请逐个勾选所需文件。');
      } else {
        setMessage('已选中文件夹内的素材。');
      }
    } catch (error) {
      setMessage(assetError(error));
    } finally {
      onFolderPending(false);
    }
  }

  const visible = taskId ? results.filter(item => item.title.toLowerCase().includes(keyword.trim().toLowerCase())) : results;
  const locked = hydrating || addingFolder;

  return <details className="form-disclosure" open={open} onToggle={event => setOpen(event.currentTarget.open)}>
    <summary>参考素材 {selection.length > 0 && <span className="muted">已选 {selection.length} 项</span>}</summary>
    <div className="form-stack">
      {selection.length > 0 && <ul className="button-row" aria-label="已选参考素材">{selection.map(item => <li key={referenceKey(item)}>
        <button type="button" className="btn-secondary" disabled={locked} onClick={() => toggle(item, false)}>移除 {item.title}</button>
      </li>)}</ul>}
      {prefillMessage && <p className="muted" role="status">{prefillMessage}</p>}
      <label>素材来源<select value={scope} disabled={locked} onChange={event => {
        setScope(event.target.value); setPage(1); setKeyword(''); setResults([]); setMore(false);
        setStatus('正在加载素材…'); setMessage('');
      }}>
        <option value="">全部素材文件</option>
        {directory.length > 0 && <optgroup label="文件夹">
          {folderOptions(directory).map(folder => <option key={folder.id} value={'folder:' + folder.id}>{folder.label}</option>)}
        </optgroup>}
        {(tasks.length > 0 || taskId) && <optgroup label="视频任务">
          {taskId && !tasks.some(task => task.id === taskId) && <option value={scope}>当前引用的任务</option>}
          {tasks.map(task => <option key={task.id} value={'task:' + task.id}>{task.video_filename}</option>)}
        </optgroup>}
      </select></label>
      {moreTasks && <div><button type="button" className="btn-secondary" disabled={locked} onClick={() => setTaskPage(taskPage + 1)}>加载更多视频任务</button></div>}
      {sourceError && <p className="muted" role="status">{sourceError}</p>}
      {folderId && <div><button type="button" className="btn-secondary" disabled={locked} onClick={() => void addFolder()}>
        {addingFolder ? '正在选择文件…' : '选中整个文件夹（含子文件夹）'}
      </button></div>}
      <label>搜索素材<input value={keyword} maxLength={100} disabled={locked} onChange={event => {
        setKeyword(event.target.value); setPage(1);
        if (!taskId) { setResults([]); setMore(false); setStatus('正在加载素材…'); }
      }} placeholder={taskId ? '片段标题' : '文件名、标题或标签'} /></label>
      {message && <p className="muted" role="status">{message}</p>}
      {hydrating ? <p role="status">正在读取预选素材…</p> :
        (status || !visible.length) && <p className="muted" role="status">{status || '没有符合条件的素材'}</p>}
      <fieldset className="choice-list" disabled={locked}>
        <legend className="sr-only">勾选参考素材</legend>
        {visible.map(item => {
          const checked = selected.has(referenceKey(item));
          const limitReached = item.kind === 'asset' ? assetCount >= REFERENCE_ASSET_LIMIT : clipCount >= REFERENCE_CLIP_LIMIT;
          return <label className="choice-row" key={item.id}>
            <input type="checkbox" checked={checked} disabled={!checked && limitReached}
              onChange={event => toggle(item, event.target.checked)} />
            <span>{item.title}<small>{item.detail}</small></span>
          </label>;
        })}
      </fieldset>
      {(assetCount >= REFERENCE_ASSET_LIMIT || clipCount >= REFERENCE_CLIP_LIMIT) && <p className="muted">
        {assetCount >= REFERENCE_ASSET_LIMIT ? '素材文件已达 12 个上限。' : '视频片段方案已达 20 段上限。'}
      </p>}
      {!taskId && (page > 1 || more) && <div className="button-row">
        <button type="button" className="btn-secondary" disabled={locked || page <= 1} onClick={() => setPage(page - 1)}>上一页素材</button>
        <button type="button" className="btn-secondary" disabled={locked || !more} onClick={() => setPage(page + 1)}>下一页素材</button>
      </div>}
    </div>
  </details>;
}
