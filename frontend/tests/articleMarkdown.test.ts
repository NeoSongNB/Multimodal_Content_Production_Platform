import assert from 'node:assert/strict';
import test from 'node:test';
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { createServer } from 'vite';

import type ArticleBody from '../src/components/ArticleBody.tsx';

test('article Markdown renders Chinese emphasis and a thematic break safely', async () => {
  const vite = await createServer({
    configFile: false,
    optimizeDeps: { noDiscovery: true, include: [] },
    server: { middlewareMode: true, watch: null, hmr: false },
  });
  try {
    const { default: Body } = await vite.ssrLoadModule('/src/components/ArticleBody.tsx') as {
      default: typeof ArticleBody;
    };
    const text = [
      '# 写在最后',
      '你值得被爱。',
      '---',
      '**你最近一次被爱戳中的瞬间是什么？**',
      '1. 第一项\n2. 第二项',
      '<script>alert(1)</script>',
      '[链接](javascript:alert%281%29)',
      '![图片说明](https://example.test/image.png)',
    ].join('\n\n');
    const html = renderToStaticMarkup(createElement(Body, { text }));

    assert.match(html, /<h3>写在最后<\/h3>/);
    assert.match(html, /<hr\s*\/?>/);
    assert.match(html, /<strong>你最近一次被爱戳中的瞬间是什么？<\/strong>/);
    assert.match(html, /<ol>\s*<li>第一项<\/li>\s*<li>第二项<\/li>/);
    assert.match(html, /<span>图片说明<\/span>/);
    assert.doesNotMatch(html, /<script|javascript:|<img|\*\*你最近/);
  } finally {
    await vite.close();
  }
});
