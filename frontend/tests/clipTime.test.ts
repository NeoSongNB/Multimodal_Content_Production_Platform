import test from 'node:test';
import assert from 'node:assert/strict';

import { formatClipRange, formatClipTime, getClipDisplayRange, groupTranscriptByClip } from '../src/utils/clipTime.ts';

test('音频直传任务会把容器偏移换算回剪映时间', () => {
  const range = getClipDisplayRange({
    startTime: 2482,
    endTime: 2533,
    videoStartOffset: 2482,
    hasGeneratedClip: false,
  });

  assert.deepEqual(range, {
    startTime: 0,
    endTime: 51,
  });
  assert.equal(formatClipTime(range.startTime), '0:00');
  assert.equal(formatClipTime(range.endTime), '0:51');
});

test('已生成视频切片的任务保留原始切片时间', () => {
  const range = getClipDisplayRange({
    startTime: 2482,
    endTime: 2533,
    videoStartOffset: 2482,
    hasGeneratedClip: true,
  });

  assert.deepEqual(range, {
    startTime: 2482,
    endTime: 2533,
  });
});

test('没有显著偏移时直接显示原时间', () => {
  const range = getClipDisplayRange({
    startTime: 71,
    endTime: 154,
    videoStartOffset: 0.4,
    hasGeneratedClip: false,
  });

  assert.deepEqual(range, {
    startTime: 71,
    endTime: 154,
  });
  assert.equal(formatClipTime(range.startTime), '1:11');
  assert.equal(formatClipTime(range.endTime), '2:34');
});

test('转录按候选片段时间分组，保留未覆盖分句和跨边界分句', () => {
  const transcript = [
    { start: 120, end: 125, text: '片段之外' },
    { start: 112, end: 115, text: '仅第二段' },
    { start: 108, end: 112, text: '跨过两个片段的边界' },
    { start: 100, end: 103, text: '仅第一段' },
  ];
  const clips = [
    { id: 'second', title: '第二段', start_time: 110, end_time: 120 },
    { id: 'first', title: '第一段', start_time: 100, end_time: 110 },
  ];

  const { groups, unassigned } = groupTranscriptByClip(transcript, clips, 100);

  assert.deepEqual(groups.map(group => group.clip.id), ['first', 'second']);
  assert.deepEqual(groups[0].range, { startTime: 0, endTime: 10 });
  assert.deepEqual(groups[0].lines.map(line => line.text), ['仅第一段', '跨过两个片段的边界']);
  assert.deepEqual(groups[1].lines.map(line => line.text), ['跨过两个片段的边界', '仅第二段']);
  assert.deepEqual(unassigned, [{ start: 20, end: 25, text: '片段之外' }]);
  assert.equal(transcript[0].start, 120);
});

test('没有候选片段时保留全文，已生成的片段使用其已有的时间轴', () => {
  const transcript = [{ start: 105, end: 108, text: '已有转录' }];
  const { groups, unassigned } = groupTranscriptByClip(transcript, [], 100);
  assert.deepEqual(groups, []);
  assert.deepEqual(unassigned, [{ start: 5, end: 8, text: '已有转录' }]);

  const clip = { id: 'existing', title: '已生成片段', start_time: 5, end_time: 8, download_url: '/clip.mp4' };
  const { groups: existing } = groupTranscriptByClip(transcript, [clip], 100);
  assert.deepEqual(existing[0].lines, unassigned);
});

test('亚秒片段保留毫秒范围，普通片段保持原有格式', () => {
  assert.equal(formatClipRange(379.13, 379.49), '6:19.130 – 6:19.490');
  assert.equal(formatClipRange(0, 34.49), '0:00 – 0:34');
});
