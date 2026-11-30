export async function readEventStream(response: Response, receive: (event: string, data: string) => void) {
  if (!response.body || !response.headers.get('Content-Type')?.includes('text/event-stream')) {
    throw new Error('服务未返回有效的事件流。');
  }
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = '';
  let event = 'message';
  let data: string[] = [];

  function readLine(rawLine: string) {
    const line = rawLine.replace(/\r$/, '');
    if (!line) {
      if (data.length) receive(event, data.join('\n'));
      event = 'message';
      data = [];
      return;
    }
    if (line.startsWith('event:')) event = line.slice(6).trim();
    if (line.startsWith('data:')) data.push(line.slice(5).replace(/^ /, ''));
  }

  try {
    for (;;) {
      const chunk = await reader.read();
      if (chunk.done) return;
      buffer += chunk.value;
      const lines = buffer.split('\n');
      buffer = lines.pop() ?? '';
      lines.forEach(readLine);
    }
  } finally {
    await reader.cancel().catch(() => {});
    reader.releaseLock();
  }
}
