import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import ContentStatus from '../components/ContentStatus';
import StudioIcon from '../components/StudioIcon';
import { apiMessage, apiStatus } from '../services/api';
import { activeContent, type ContentRun } from '../types/content';
import { contentApi as service } from '../services/contentApi';
import { formatCreatedAt } from '../utils/taskTime';

export default function ContentListPage() {
  const [page, setPage] = useState(1);
  const [refresh, setRefresh] = useState(0);
  const [result, setResult] = useState<{ items: ContentRun[]; total: number; page_size: number }>();
  const [error, setError] = useState('');

  useEffect(() => {
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;
    async function load() {
      try {
        const current = await service.list(page, controller.signal);
        if (controller.signal.aborted) return;
        setError('');
        setResult(current);
        if (current.items.some(run => activeContent.has(run.status))) timer = setTimeout(load, 3000);
      } catch (problem) {
        if (controller.signal.aborted) return;
        const missing = apiStatus(problem) === 404;
        setError(missing ? '图文服务尚未开放。' : apiMessage(problem, '无法加载图文工作流。'));
      }
    }
    void load();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [page, refresh]);

  const pages = result ? Math.max(1, Math.ceil(result.total / result.page_size)) : 1;
  return (
    <>
      <header className="page-heading">
        <div><h1>图文生产</h1><p>从选题到文章和配图，在两道审核中确认内容。</p></div>
        <Link className="btn-primary" to="/content/new"><StudioIcon name="plus" />新建图文</Link>
      </header>
      <section className="surface">
        <div className="section-heading"><h2>工作流</h2>{result && <span className="muted">{result.total} 条</span>}</div>
        {error ? <div className="empty-state" role="status">
          <StudioIcon name="article" /><h3>{error}</h3>
          <div className="button-row">
            <button className="btn-secondary" onClick={() => { setError(''); setRefresh(value => value + 1); }}>重新连接</button>
          </div>
        </div> : !result ? <p className="empty-state" role="status">正在加载工作流…</p> : result.items.length === 0 ?
          <div className="empty-state"><StudioIcon name="article" /><h3>还没有图文工作流</h3><p>填写一个方向，开始生成候选选题。</p>
            <Link className="btn-secondary" to="/content/new">新建图文</Link></div> :
          <div className="table-scroll"><table className="studio-table">
            <thead><tr><th>选题方向</th><th>状态</th><th>创建时间</th><th><span className="sr-only">操作</span></th></tr></thead>
            <tbody>{result.items.map(run => <tr key={run.workflow_id}>
              <td><Link className="table-title" to={'/content/' + run.workflow_id}>{run.topic_direction || run.request?.topic_direction || '图文工作流'}</Link></td>
              <td><ContentStatus status={run.status} /></td>
              <td className="tabular">{formatCreatedAt(run.created_at)}</td>
              <td><Link className="btn-quiet" to={'/content/' + run.workflow_id}>{run.status.endsWith('_pending') ? '去审核' : '查看'}</Link></td>
            </tr>)}</tbody>
          </table></div>}
        {pages > 1 && <nav className="pagination" aria-label="图文分页">
          <button className="btn-secondary" disabled={page <= 1} onClick={() => setPage(page - 1)}>上一页</button>
          <span>{page} / {pages}</span>
          <button className="btn-secondary" disabled={page >= pages} onClick={() => setPage(page + 1)}>下一页</button>
        </nav>}
      </section>
    </>
  );
}
