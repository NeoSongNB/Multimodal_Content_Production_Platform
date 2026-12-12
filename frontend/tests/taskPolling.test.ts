import test from 'node:test';
import assert from 'node:assert/strict';

import { LIST_POLL_INTERVAL_MS, listPollRetryDelay, shouldPollTaskList } from '../src/utils/taskPolling.ts';

test('存在 pending 任务时继续轮询', () => {
  assert.equal(
    shouldPollTaskList([
      { status: 'pending' },
      { status: 'done' },
    ]),
    true,
  );
});

test('存在处理中任务时继续轮询', () => {
  assert.equal(
    shouldPollTaskList([
      { status: 'analyzing' },
      { status: 'done' },
    ]),
    true,
  );
});

test('全部任务都结束时停止轮询', () => {
  assert.equal(
    shouldPollTaskList([
      { status: 'done' },
      { status: 'failed' },
    ]),
    false,
  );
});

test('暂时断线时延长轮询间隔，权限和参数错误需要手动处理', () => {
  assert.equal(listPollRetryDelay(undefined, LIST_POLL_INTERVAL_MS), 6000);
  assert.equal(listPollRetryDelay(503, 24000), 30000);
  assert.equal(listPollRetryDelay(429, 6000), 12000);
  assert.equal(listPollRetryDelay(401, 3000), undefined);
  assert.equal(listPollRetryDelay(404, 3000), undefined);
});
