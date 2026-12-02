import test from 'node:test';
import assert from 'node:assert/strict';

import { mergeReferences, referenceInput, referenceKey, type ReferenceItem } from '../src/utils/referenceSelection.ts';

function file(id: string, sourceClipId?: string): ReferenceItem {
  return { kind: 'asset', id, sourceClipId, title: id, detail: '素材文件' };
}

function clip(id: string, taskId = 'task-1'): ReferenceItem {
  return { kind: 'clip', id, taskId, title: id, detail: '0:00 – 0:10' };
}

test('同一视频片段和归档文件共用一个选择状态', () => {
  const selected = clip('clip-1');
  const archived = file('mp4-1', 'clip-1');
  assert.equal(referenceKey(selected), referenceKey(archived));
  assert.deepEqual(mergeReferences([selected], [archived, file('image-1')]), [selected, file('image-1')]);
  assert.deepEqual(referenceInput(mergeReferences([archived], [selected, file('image-1')])!).reference_asset_ids, ['mp4-1', 'image-1']);
});

test('文件夹批量选择超过上限时保持已有选择', () => {
  const current = Array.from({ length: 11 }, (_, i) => file('image-' + i));
  assert.equal(mergeReferences(current, [file('image-11'), file('image-12')]), null);
  assert.equal(current.length, 11);
  assert.equal(mergeReferences(current, [current[0], file('image-11')])?.length, 12);
});

test('同一任务的预选和多个任务的未归档片段保留原接口语义', () => {
  assert.deepEqual(referenceInput([clip('clip-1'), file('image-1')]), {
    video_task_id: 'task-1', clip_ids: ['clip-1'], reference_asset_ids: ['image-1'],
  });
  assert.deepEqual(referenceInput([clip('clip-1'), clip('clip-2', 'task-2')]), { clip_ids: ['clip-1', 'clip-2'] });
  assert.deepEqual(referenceInput([]), {});
});
