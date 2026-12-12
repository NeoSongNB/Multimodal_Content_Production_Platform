import { useEffect, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import ContentStatus from '../components/ContentStatus';
import { EmptyState, ErrorState, LoadingSkeleton } from '../components/AsyncState';
import StudioIcon from '../components/StudioIcon';
import { apiMessage, apiStatus } from '../services/api';
import { activeContent, type ContentRun } from '../types/content';
import { contentApi as service } from '../services/contentApi';
import { lastPage, pageParams, readPage } from '../utils/pagination';
import { LIST_POLL_INTERVAL_MS, listPollRetryDelay } from '../utils/taskPolling';
import { formatCreatedAt } from '../utils/taskTime';

export default function ContentListPage() {
  const [params, setParams] = useSearchParams();
  const page = readPage(params.get('page'), 10000);
  const [loadedPage, setLoadedPage] = useState<number>();
  const [refreshing, setRefreshing] = useState(false);
  const [refresh, setRefresh] = useState(0);
  const [result, setResult] = useState<{ items: ContentRun[]; total: number; page_size: number }>();
  const [error, setError] = useState('');

  useEffect(() => {
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;
    let polling = false;
    let delay = LIST_POLL_INTERVAL_MS;
    async function load() {
      try {
        const current = await service.list(page, controller.signal);
        if (controller.signal.aborted) return;
        const last = lastPage(current.total, current.page_size);
        if (page > last) {
          setParams(params => pageParams(params, last), { replace: true });
          return;
        }
        setError('');
        setResult(current);
        setLoadedPage(page);
        setRefreshing(false);
        polling = current.items.some(run => activeContent.has(run.status));
        delay = LIST_POLL_INTERVAL_MS;
        if (polling) timer = setTimeout(load, delay);
      } catch (problem) {
        if (controller.signal.aborted) return;
        setRefreshing(false);
        const status = apiStatus(problem);
        setError(status === 404 ? '图文服务尚未开放。' : apiMessage(problem, '无法加载图文工作流。'));
        const retryDelay = listPollRetryDelay(status, delay);
        if (polling && retryDelay !== undefined) {
          delay = retryDelay;
          timer = setTimeout(load, delay);
        }
      }
    }
    void load();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [page, refresh, setParams]);

  function retryLoad() {
    setRefreshing(true);
    setError('');
    setRefresh(value => value + 1);
  }

  function changePage(next: number) {
    setError('');
    setParams(current => pageParams(current, next));
  }

  const pending = refreshing || (loadedPage !== page && !error);
  const pages = result ? lastPage(result.total, result.page_size) : 1;
  return (
    <>
      <header className="page-heading">
        <div><h1>图文生产</h1><p>从选题到文章和配图，在两道审核中确认内容。</p></div>
        <Link className="btn-primary" to="/content/new"><StudioIcon name="plus" />新建图文</Link>
      </header>
      <section className="surface">
        <div className="section-heading"><h2>工作流</h2>{result && <span className="muted">{result.total} 条</span>}</div>
        {error && result && <div className="inline-feedback is-error" role="status">
          {error} <button type="button" className="btn-quiet" onClick={retryLoad}>重新连接</button>
        </div>}
        <div className="list-reserve" aria-busy={result ? pending : undefined}>
          {!result ? (error ? <ErrorState message={error} onRetry={retryLoad} />
            : <LoadingSkeleton variant="table" label="正在加载工作流…" />) : result.items.length === 0 ?
            <EmptyState icon="article" title="还没有图文工作流" description="填写一个方向，开始生成候选选题。">
              <Link className="btn-secondary" to="/content/new">新建图文</Link>
            </EmptyState> :
            <div className="table-scroll" role="region" aria-label="图文工作流表格" tabIndex={0}><table className="studio-table">
              <thead><tr><th>选题方向</th><th>状态</th><th>创建时间</th><th aria-label="操作" /></tr></thead>
              <tbody>{result.items.map(run => <tr key={run.workflow_id}>
                <td><Link className="table-title" to={'/content/' + run.workflow_id}>{run.topic_direction || run.request?.topic_direction || '图文工作流'}</Link></td>
                <td><ContentStatus status={run.status} /></td>
                <td className="tabular">{formatCreatedAt(run.created_at)}</td>
                <td><Link className="btn-quiet" to={'/content/' + run.workflow_id}>{run.status.endsWith('_pending') ? '去审核' : '查看'}</Link></td>
              </tr>)}</tbody>
            </table></div>}
        </div>
        {pending && result && <p className="inline-feedback" role="status">正在更新…</p>}
        {pages > 1 && <nav className="pagination" aria-label="图文分页">
          <button className="btn-secondary" disabled={page <= 1 || pending} onClick={() => changePage(page - 1)}>上一页</button>
          <span className="tabular">{loadedPage ?? page} / {pages}</span>
          <button className="btn-secondary" disabled={page >= pages || pending} onClick={() => changePage(page + 1)}>下一页</button>
        </nav>}
      </section>
    </>
  );
}
