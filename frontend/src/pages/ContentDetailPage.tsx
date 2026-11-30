import { Fragment, useCallback, useEffect, useRef, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import ContentStatus from '../components/ContentStatus';
import StudioIcon from '../components/StudioIcon';
import { apiMessage } from '../services/api';
import { activeContent, contentStatuses } from '../types/content';
import type { ContentHistory, ContentSnapshot, Review } from '../types/content';
import { contentApi as service } from '../services/contentApi';
import { formatCreatedAt } from '../utils/taskTime';

const stages = ['选题审核', '文章审核', '配图结果'];

function ArticleBody({ text }: { text: string }) {
  return <div className="article-body">{text.split(/\r?\n\r?\n/).filter(Boolean).map((section, index) => {
    const heading = /^(#{1,3}) (.*)$/.exec(section);
    if (heading) return heading[1].length === 1 ? <h3 key={index}>{heading[2]}</h3> : <h4 key={index}>{heading[2]}</h4>;
    const lines = section.split(/\r?\n/);
    if (lines.every(line => /^[-*] /.test(line))) {
      return <ul key={index}>{lines.map((line, position) => <li key={position}>{line.slice(2)}</li>)}</ul>;
    }
    return <p key={index}>{section}</p>;
  })}</div>;
}

export default function ContentDetailPage() {
  const { workflowId = '' } = useParams();
  const [snapshot, setSnapshot] = useState<ContentSnapshot>();
  const [error, setError] = useState('');
  const [selected, setSelected] = useState('');
  const [feedback, setFeedback] = useState('');
  const [rejecting, setRejecting] = useState(false);
  const [busy, setBusy] = useState('');
  const [stream, setStream] = useState<{ version: number; text: string }>();
  const [history, setHistory] = useState<ContentHistory[]>();
  const [historyOpen, setHistoryOpen] = useState(false);
  const [historyError, setHistoryError] = useState('');
  const [historyRevision, setHistoryRevision] = useState(0);
  const actionController = useRef<AbortController | null>(null);
  const attempt = useRef<{ fingerprint: string; key: string } | undefined>(undefined);

  const refresh = useCallback(async (signal: AbortSignal) => {
    const next = await service.snapshot(workflowId, signal);
    if (!signal.aborted) setSnapshot(next);
    return next;
  }, [workflowId]);

  useEffect(() => {
    const controller = new AbortController();
    void refresh(controller.signal).catch(problem => {
      if (!controller.signal.aborted) setError(apiMessage(problem, '无法加载这个工作流。'));
    });
    return () => { controller.abort(); actionController.current?.abort(); };
  }, [refresh]);

  const status = snapshot?.run.status;
  const active = status !== undefined && activeContent.has(status);
  useEffect(() => {
    if (!active || busy) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function poll() {
      try {
        const next = await refresh(controller.signal);
        if (!controller.signal.aborted && !activeContent.has(next.run.status)) return;
      } catch {
        // A later read can recover a temporary connection failure.
      }
      if (!controller.signal.aborted) timer = setTimeout(poll, 2000);
    }
    timer = setTimeout(poll, 2000);
    return () => { controller.abort(); clearTimeout(timer); };
  }, [active, busy, refresh]);

  useEffect(() => {
    if (!historyOpen) return;
    const controller = new AbortController();
    void service.history(workflowId, controller.signal).then(items => {
      if (!controller.signal.aborted) {
        setHistory(items);
        setHistoryError('');
      }
    }).catch(() => { if (!controller.signal.aborted) setHistoryError('审核历史暂时不可用。'); });
    return () => controller.abort();
  }, [historyOpen, historyRevision, workflowId]);

  async function runAction(label: string, fingerprint: string, execute: (key: string, signal: AbortSignal) => Promise<void>) {
    if (actionController.current) return;
    const controller = new AbortController();
    actionController.current = controller;
    if (attempt.current?.fingerprint !== fingerprint) attempt.current = { fingerprint, key: crypto.randomUUID() };
    setBusy(label);
    setError('');
    setStream(undefined);
    try {
      await execute(attempt.current.key, controller.signal);
      await refresh(controller.signal);
      if (!controller.signal.aborted) {
        attempt.current = undefined;
        setSelected('');
        setFeedback('');
        setRejecting(false);
        setHistoryRevision(value => value + 1);
      }
    } catch (problem) {
      if (controller.signal.aborted) return;
      setError(apiMessage(problem, '操作失败，请刷新工作流后重试。'));
      const latest = await refresh(controller.signal).catch(() => undefined);
      if (latest && (latest.run.status !== status || latest.run.topic_round !== snapshot?.run.topic_round ||
          latest.run.article_version !== snapshot?.run.article_version)) {
        setSelected('');
        setRejecting(false);
        setHistoryRevision(value => value + 1);
      }
    } finally {
      if (!controller.signal.aborted) {
        setBusy('');
        setStream(undefined);
      }
      if (actionController.current === controller) actionController.current = null;
    }
  }

  function submitReview(decision: Review) {
    void runAction('正在提交审核…', JSON.stringify(decision), (key, signal) =>
      service.review(workflowId, decision, key, (text, version) => {
        if (!signal.aborted) setStream(previous => ({
          version, text: (previous?.version === version ? previous.text : '') + text,
        }));
      }, signal));
  }

  const back = <Link className="back-link" to="/content"><StudioIcon name="back" />工作流列表</Link>;
  if (!snapshot) return <>{back}<section className="surface empty-state" role="status">
    <h1>{error || '正在加载工作流…'}</h1>
    {error && <button className="btn-secondary" onClick={() => window.location.reload()}>重新加载</button>}
  </section></>;

  const { run, topics, article, images } = snapshot;
  const topicReview = run.status === 'topic_review_pending';
  const articleReview = run.status === 'article_review_pending';
  const topicRound = run.topic_round;
  const articleVersion = article?.article_version ?? run.article_version;
  const phase = run.status.includes('topics') || topicReview || run.status === 'pending' ? 0
    : run.status.includes('article') ? 1 : run.status === 'failed' && !articleVersion ? 0 : 2;
  const title = run.topic_direction ?? run.request?.topic_direction ?? '图文工作流';
  const canCancel = active || topicReview || articleReview || run.status === 'partial_failed' || run.status === 'failed';
  const canRetry = run.failed_node === 'generate_images' && (run.status === 'failed' || run.status === 'partial_failed');
  const selectedIsCurrent = topics.some(topic => topic.id === selected);
  const hasReview = (topicReview && Boolean(topicRound)) || (articleReview && Boolean(articleVersion && article));

  return (
    <>
      {back}
      <header className="page-heading"><div><h1>{title}</h1><p>{run.selected_topic ? '已选主题 · ' + run.selected_topic : '图文生产工作台'}</p></div>
        <ContentStatus status={run.status} /></header>
      <ol className="flow-steps surface" aria-label="工作流阶段">
        {stages.map((stage, index) => <li key={stage} data-step={index < phase || run.status === 'completed' ? 'complete' : index === phase ? 'current' : 'next'}
          aria-current={index === phase ? 'step' : undefined}>
          <span>{index < phase || run.status === 'completed' ? <StudioIcon name="check" /> : index + 1}</span>{stage}
        </li>)}
      </ol>
      <div className="detail-grid">
        <section className="surface work-panel">
          <header className="section-heading">
            <h2>{stream ? '正在生成文章' : topicReview ? '候选选题' : articleReview ? '文章草稿' : images.length ? '配图结果' : '工作流进度'}</h2>
            {topicReview && !stream && topicRound && <span className="version-tag">第 {topicRound} 轮</span>}
            {(stream || (articleReview && articleVersion)) && <span className="version-tag">V{stream?.version ?? articleVersion}</span>}
          </header>
          <div className="work-body">
            {stream ? <ArticleBody text={stream.text} /> : topicReview ?
              <fieldset className="choice-list">
                <legend className="sr-only">从候选中选择一项</legend>
                {!topics.length && <p className="muted">当前轮次暂无候选，请刷新工作流。</p>}
                {topics.map((topic, index) => <label className="choice-row" key={topic.id}>
                  <input type="radio" name="selected-topic" value={topic.id} checked={selected === topic.id} disabled={Boolean(busy)}
                    onChange={() => setSelected(topic.id)} />
                  <span><small>候选 {index + 1}</small>{topic.title}</span>
                </label>)}
              </fieldset> : articleReview && article ? <ArticleBody text={article.content} /> :
              images.length ? <>
                <div className="image-results">{images.map(item => {
                  const id = item.image_item_id ?? item.id;
                  return <div className="result-tile" key={id ?? item.index}>
                    {item.preview_url && <img src={item.preview_url} alt={item.visual_point ?? '生成配图'} loading="lazy" />}
                    <strong>配图 {item.index + 1}</strong>
                    {item.visual_point && <p>{item.visual_point}</p>}
                    <span className="muted">{item.status === 'completed' ? (item.asset_id ? '已归档' : '素材已不可用') : item.status === 'failed'
                      ? (item.error_stage === 'storage' ? '归档失败' : '生成失败') : item.status === 'cancelled' ? '已取消' : '处理中'}</span>
                    {item.status === 'completed' && item.asset_id && <Link className="btn-quiet" to={'/assets/' + item.asset_id}>在素材中心查看</Link>}
                    {canRetry && item.status === 'failed' && id && <button className="btn-quiet" disabled={Boolean(busy)} onClick={() => {
                      void runAction('正在重试配图…', 'retry:' + id, (key, signal) => service.retry(workflowId, [id], key, signal));
                    }}>重试此图</button>}
                  </div>;
                })}</div>
                {article && <details className="form-disclosure"><summary>查看已通过的文章</summary><ArticleBody text={article.content} /></details>}
              </> : <div className="stage-note" role="status">
                <strong>{contentStatuses[run.status] ?? run.status}</strong>
                <p>{run.error ?? (active ? '工作流仍在运行，可离开页面后回来查看。' : '当前没有可展示的配图。')}</p>
              </div>}
            {error && <p className="form-error" role="alert">{error}</p>}
            {busy && <p className="muted" role="status">{busy}</p>}
            {rejecting && hasReview && <label className="form-stack review-feedback">修改意见
              <textarea rows={3} value={feedback} disabled={Boolean(busy)} onChange={event => setFeedback(event.target.value)} placeholder="说明希望调整的内容" />
            </label>}
          </div>
          {(hasReview || canRetry || canCancel) && <footer className="form-actions">
            {canCancel && !rejecting && <button className="btn-quiet" type="button" disabled={Boolean(busy)} onClick={() => {
              if (window.confirm('确认取消当前工作流？')) void runAction('正在取消…', 'cancel', (key, signal) => service.cancel(workflowId, key, signal));
            }}>取消工作流</button>}
            {canRetry && <button className="btn-primary" disabled={Boolean(busy)} onClick={() => {
              const ids = images.flatMap(item => {
                const id = item.image_item_id ?? item.id;
                return item.status === 'failed' && id ? [id] : [];
              });
              void runAction('正在重试…', 'retry:' + ids.join(','), (key, signal) => service.retry(workflowId, ids, key, signal));
            }}>重试失败配图</button>}
            {hasReview && (rejecting ? <>
              <button className="btn-secondary" disabled={Boolean(busy)} onClick={() => setRejecting(false)}>返回审核</button>
              <button className="btn-primary" disabled={Boolean(busy) || !feedback.trim()} onClick={() => {
                if (topicReview && topicRound) submitReview({ stage: 'topic_review', action: 'reject', data: { topic_round: topicRound, feedback: feedback.trim() } });
                if (articleReview && articleVersion) submitReview({ stage: 'article_review', action: 'reject', data: { article_version: articleVersion, feedback: feedback.trim() } });
              }}>提交修改意见</button>
            </> : <>
              <button className="btn-secondary" disabled={Boolean(busy)} onClick={() => setRejecting(true)}>{topicReview ? '驳回重做' : '驳回重写'}</button>
              <button className="btn-primary" disabled={Boolean(busy) || (topicReview && !selectedIsCurrent)} onClick={() => {
                if (topicReview && topicRound) submitReview({ stage: 'topic_review', action: 'approve', data: { topic_round: topicRound, selected_topic_id: selected } });
                if (articleReview && articleVersion) submitReview({ stage: 'article_review', action: 'approve', data: { article_version: articleVersion } });
              }}>{topicReview ? '通过并生成文章' : '通过并生成配图'}</button>
            </>)}
          </footer>}
        </section>
        <aside className="surface work-sidebar">
          <div className="section-heading"><h2>创作参考</h2></div>
          <div className="work-body">
            <dl className="reference-list">
              <div><dt>选题方向</dt><dd>{title}</dd></div>
              {run.request?.target_platform && <div><dt>目标平台</dt><dd>{run.request.target_platform}</dd></div>}
              {run.request?.video_task_id && <div><dt>视频片段</dt><dd>
                <Link to={'/tasks/' + run.request.video_task_id}>查看引用任务{run.request.clip_ids?.length ? ' · ' + run.request.clip_ids.length + ' 段' : ''}</Link>
              </dd></div>}
            </dl>
            <details className="form-disclosure" onToggle={event => setHistoryOpen(event.currentTarget.open)}>
              <summary>审核历史</summary>
              {historyError ? <p role="status">{historyError}</p> : !history ? <p>正在读取…</p> : history.length === 0 ? <p>暂无审核记录</p> :
                <dl className="reference-list">
                  {history.map((item, index) => <Fragment key={item.id ?? index}><div>
                    <dt>{item.stage === 'topic_review' ? '选题' : '文章'} · {item.action === 'approve' ? '通过' : '驳回'}</dt>
                    <dd>{item.data?.feedback || (item.created_at ? formatCreatedAt(item.created_at) : '已提交')}</dd>
                  </div></Fragment>)}
                </dl>}
            </details>
          </div>
        </aside>
      </div>
    </>
  );
}
