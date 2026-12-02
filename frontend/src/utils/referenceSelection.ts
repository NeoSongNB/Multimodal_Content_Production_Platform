import type { ContentInput } from '../types/content';

export const REFERENCE_ASSET_LIMIT = 12;
export const REFERENCE_CLIP_LIMIT = 20;

type FileReference = { kind: 'asset'; id: string; title: string; detail: string; sourceClipId?: string | null };
type ClipReference = { kind: 'clip'; id: string; title: string; detail: string; taskId: string };

export type ReferenceItem = FileReference | ClipReference;

export function referenceKey(item: ReferenceItem) {
  if (item.kind === 'clip') return 'clip:' + item.id;
  return item.sourceClipId ? 'clip:' + item.sourceClipId : 'asset:' + item.id;
}

export function mergeReferences(current: ReferenceItem[], incoming: ReferenceItem[]) {
  const selection = new Map(current.map(item => [referenceKey(item), item]));
  let assets = current.filter(item => item.kind === 'asset').length;
  let clips = current.length - assets;
  for (const item of incoming) {
    const key = referenceKey(item);
    if (selection.has(key)) continue;
    if (item.kind === 'asset') {
      if (++assets > REFERENCE_ASSET_LIMIT) return null;
    } else if (++clips > REFERENCE_CLIP_LIMIT) {
      return null;
    }
    selection.set(key, item);
  }
  return [...selection.values()];
}

export function referenceInput(items: ReferenceItem[]): Pick<ContentInput, 'video_task_id' | 'clip_ids' | 'reference_asset_ids'> {
  const assets = items.filter(item => item.kind === 'asset');
  const clips = items.filter(item => item.kind === 'clip');
  const tasks = new Set(clips.map(item => item.taskId));
  return {
    ...(assets.length ? { reference_asset_ids: assets.map(item => item.id) } : {}),
    ...(clips.length ? { clip_ids: clips.map(item => item.id) } : {}),
    ...(tasks.size === 1 ? { video_task_id: clips[0].taskId } : {}),
  };
}
