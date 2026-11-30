import { useEffect, useState } from 'react';
import { assetError, categoryName, getAsset, listAssets, type Asset } from '../services/assets';

export default function ReferenceAssets({ ids, onChange }: { ids: string[]; onChange: (ids: string[]) => void }) {
  const [open, setOpen] = useState(ids.length > 0);
  const [keyword, setKeyword] = useState('');
  const [page, setPage] = useState(1);
  const [results, setResults] = useState<Asset[]>([]);
  const [more, setMore] = useState(false);
  const [status, setStatus] = useState('');
  const [chosen, setChosen] = useState<Asset[]>([]);

  useEffect(() => {
    if (!open) return;
    let current = true;
    const timer = window.setTimeout(() => {
      setStatus('正在加载素材…');
      void listAssets({ keyword, page, page_size: 8 }).then(data => {
        if (current) {
          setResults(data.items);
          setMore(page * data.page_size < data.total);
          setStatus(data.items.length ? '' : '没有符合条件的素材');
        }
      }).catch(error => { if (current) setStatus(assetError(error)); });
    }, 180);
    return () => { current = false; window.clearTimeout(timer); };
  }, [open, keyword, page]);

  useEffect(() => {
    let current = true;
    void Promise.allSettled(ids.map(getAsset)).then(rows => {
      if (current) setChosen(rows.flatMap(row => row.status === 'fulfilled' ? [row.value] : []));
    });
    return () => { current = false; };
  }, [ids]);

  return <details className="form-disclosure" open={open} onToggle={event => setOpen(event.currentTarget.open)}>
    <summary>素材参考 {ids.length > 0 && <span className="muted">已选 {ids.length} 件</span>}</summary>
    <div className="form-stack">
      {ids.length > 0 && <ul className="button-row">{ids.map(id => <li key={id}>
        <button type="button" className="btn-secondary" onClick={() => onChange(ids.filter(item => item !== id))}>
          移除 {chosen.find(item => item.id === id)?.title || '所选素材'}
        </button>
      </li>)}</ul>}
      <label>搜索素材<input value={keyword} onChange={event => { setKeyword(event.target.value); setPage(1); }}
        placeholder="文件名、标题或标签" /></label>
      {status && <p className="muted" role="status">{status}</p>}
      {results.map(item => <label className="choice-row" key={item.id}>
        <input type="checkbox" checked={ids.includes(item.id)} disabled={ids.length >= 12 && !ids.includes(item.id)}
          onChange={event => onChange(event.target.checked ? [...ids, item.id] : ids.filter(id => id !== item.id))} />
        <span>{item.title || item.filename}<small>{categoryName[item.category]}</small></span>
      </label>)}
      {(page > 1 || more) && <div className="button-row">
        <button type="button" className="btn-secondary" disabled={page <= 1} onClick={() => setPage(page - 1)}>上一页素材</button>
        <button type="button" className="btn-secondary" disabled={!more} onClick={() => setPage(page + 1)}>下一页素材</button>
      </div>}
    </div>
  </details>;
}
