export async function readEventStream(response: Response, receive: (event: string, data: string) => void) {
  const type = response.headers.get('Content-Type')?.split(';', 1)[0].trim().toLowerCase();
  if (!response.body || type !== 'text/event-stream') {
    throw new Error('服务未返回有效的事件流。');
  }
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = '';
  let endedWithCr = false;
  let event = 'message';
  let data: string[] = [];

  function readLine(line: string) {
    if (!line) {
      if (data.length) receive(event, data.join('\n'));
      event = 'message';
      data = [];
      return;
    }
    const separator = line.indexOf(':');
    const field = separator < 0 ? line : line.slice(0, separator);
    const value = separator < 0 ? '' : line.slice(separator + 1).replace(/^ /, '');
    if (field === 'event') event = value || 'message';
    if (field === 'data') data.push(value);
  }

  try {
    for (;;) {
      const chunk = await reader.read();
      if (chunk.done) return;
      const value = chunk.value;
      if (!value) continue;
      // A CRLF pair may be split between two network chunks.
      buffer += endedWithCr && value.startsWith('\n') ? value.slice(1) : value;
      endedWithCr = value.endsWith('\r');
      const lines = buffer.split(/\r\n|\r|\n/);
      buffer = lines.pop() ?? '';
      lines.forEach(readLine);
    }
  } finally {
    await reader.cancel().catch(() => {});
    reader.releaseLock();
  }
}
