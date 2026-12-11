import test from 'node:test';
import assert from 'node:assert/strict';

import { readEventStream } from '../src/services/eventStream.ts';

test('事件流支持分块 CRLF、单独 CR、UTF-8 和多行数据', async () => {
  const bytes = new TextEncoder().encode(
    ': keep-alive\r\nevent: progress\r\ndata: 进度\r\ndata:  90%\r\n\r\nevent:\rdata\r\rdata: incomplete\n',
  );
  const stream = new ReadableStream<Uint8Array>({
    start(controller) {
      for (const byte of bytes) controller.enqueue(Uint8Array.of(byte));
      controller.close();
    },
  });
  const response = new Response(stream, { headers: { 'Content-Type': 'Text/Event-Stream; charset=UTF-8' } });
  const events: [string, string][] = [];
  await readEventStream(response, (event, data) => events.push([event, data]));
  assert.deepEqual(events, [['progress', '进度\n 90%'], ['message', '']]);
});

test('非 SSE 响应交给调用方处理', async () => {
  const response = new Response('invalid', { headers: { 'Content-Type': 'text/event-stream-other' } });
  await assert.rejects(readEventStream(response, () => assert.fail('unexpected event')), /有效的事件流/);
});
