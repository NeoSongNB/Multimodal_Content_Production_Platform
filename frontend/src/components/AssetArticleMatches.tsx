import { useEffect, useState } from 'react';
import { assetError, getMatchedArticle, matchAssetArticles, type AssetArticleMatch } from '../services/assets';
import StudioIcon from './StudioIcon';

function MatchedArticle({ article }: { article: AssetArticleMatch }) {
  const [body, setBody] = useState<string>();
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);

  async function read() {
    setError('');
    setLoading(true);
    try {
      setBody(await getMatchedArticle(article));
    } catch (error) {
      setError(assetError(error));
    } finally {
      setLoading(false);
    }
  }

  return <li>
    <details className="group px-4 py-3" onToggle={(event) => {
      if (event.currentTarget.open && body === undefined && !loading && !error) void read();
    }}>
      <summary className="break-words">
        <span className="font-medium text-violet-800 hover:underline">{article.title}</span>
        <span className="mt-1 line-clamp-2 text-sm text-slate-600 group-open:hidden">{article.excerpt}</span>
      </summary>
      <div className="mt-3 border-t border-slate-200 pt-3">
        {loading && <p role="status" className="text-sm text-slate-600">正在读取正文…</p>}
        {error && <div className="flex flex-wrap items-center gap-2">
          <p role="alert" className="form-error">{error}</p>
          <button className="btn-secondary" onClick={() => void read()}>重试</button>
        </div>}
        {body && <p className="max-w-[65ch] whitespace-pre-wrap break-words text-sm leading-relaxed">{body}</p>}
      </div>
    </details>
  </li>;
}

export default function AssetArticleMatches({ keyword }: { keyword: string }) {
  const [rows, setRows] = useState<AssetArticleMatch[]>();
  const [error, setError] = useState('');
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      void matchAssetArticles(keyword, controller.signal).then((result) => {
        if (!controller.signal.aborted) setRows(result);
      }).catch((error) => {
        if (!controller.signal.aborted) setError(assetError(error));
      });
    }, 180);
    return () => { window.clearTimeout(timer); controller.abort(); };
  }, [keyword, retry]);

  return <section aria-label="文章结果" className="space-y-2.5">
    <h2 className="flex items-center gap-2 font-semibold"><StudioIcon name="article" />文章结果</h2>
    {error ? <div className="flex flex-wrap items-center gap-2">
      <p role="alert" className="form-error">{error}</p>
      <button className="btn-secondary" onClick={() => { setError(''); setRetry((attempt) => attempt + 1); }}>重试</button>
    </div> : !rows ? <p role="status" className="text-sm text-slate-600">正在搜索文章…</p> : rows.length ? (
      <ul className="surface divide-y divide-slate-200">
        {rows.map((article) => <MatchedArticle key={article.workflow_id} article={article} />)}
      </ul>
    ) : <p className="text-sm text-slate-600">没有匹配的文章。</p>}
  </section>;
}
