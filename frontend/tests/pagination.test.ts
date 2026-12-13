import test from 'node:test';
import assert from 'node:assert/strict';

import { lastPage, pageParams, readPage } from '../src/utils/pagination.ts';

test('列表请求遵守服务端页码上限', () => {
  assert.equal(readPage('1000000', 10000), 10000);
  assert.equal(readPage('-2', 10000), 1);
  assert.equal(readPage('foo', 10000), 1);
});

test('书签页码必须完整匹配十进制整数', () => {
  for (const value of ['12abc', '2.5', '0x10', '2e3', ' 2', '2\n', '']) {
    assert.equal(readPage(value, 10000), 1);
  }
  assert.equal(readPage('0003', 10000), 3);
  assert.equal(readPage('9'.repeat(310), 10000), 10000);
});

test('翻页保留其他查询参数，空列表回到第一页', () => {
  const initial = new URLSearchParams('page=99&source=bookmark');
  assert.equal(pageParams(initial, lastPage(22, 20)).toString(), 'page=2&source=bookmark');
  assert.equal(pageParams(initial, lastPage(0, 20)).toString(), 'source=bookmark');
  assert.equal(initial.get('page'), '99');
});
