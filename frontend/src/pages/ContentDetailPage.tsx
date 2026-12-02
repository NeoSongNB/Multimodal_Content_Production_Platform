import { Fragment, useCallback, useEffect, useRef, useState } from 'react';
import { Link, useParams, useSearchParams } from 'react-router-dom';
import { ErrorState, LoadingSkeleton } from '../components/AsyncState';
import ConfirmDialog from '../components/ConfirmDialog';
import { useUnsavedChanges } from '../utils/useUnsavedChanges';
import ContentCanvas from '../components/ContentCanvas';
import ContentImagePlan from '../components/ContentImagePlan';
import ContentStatus from '../components/ContentStatus';
import StudioIcon from '../components/StudioIcon';
import { apiMessage } from '../services/api';
import { activeContent, contentStatuses } from '../types/content';
import type { Article, CanvasNode, CanvasState, ContentHistory, ContentSnapshot, ImageResult, Review } from '../types/content';
import { contentApi as service, contentCanvasApi } from '../services/contentApi';
import { getAssetUrl } from '../services/assets';
import { formatCreatedAt } from '../utils/taskTime';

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

function ImagePreview({ item }: { item: ImageResult }) {
  const { asset_id: assetId, preview_url: preview } = item;
  const [url, setUrl] = useState<string>();
  useEffect(() => {
    if (!assetId || preview) return;
    const controller = new AbortController();
    void getAssetUrl(assetId, false, controller.signal).then(setUrl).catch(() => {});
    return () => controller.abort();
  }, [assetId, preview]);
  return preview || url ? <img src={preview ?? url} alt={item.visual_point ?? '生成配图'} loading="lazy" /> : null;
}

export default function ContentDetailPage() {
  const { workflowId = '' } = useParams();
  const [params, setParams] = useSearchParams();
  const [canvas, setCanvas] = useState<CanvasState>();
  const [canvasError, setCanvasError] = useState('');
  const controller = useRef<AbortController | null>(null);
  const wanted = params.get('node');

  const refresh = useCallback(async () => {
    controller.current?.abort();
    const next = new AbortController();
    controller.current = next;
    try {
      const state = await contentCanvasApi.read(workflowId, next.signal);
      if (!next.signal.aborted) {
        setCanvas(state);
        setCanvasError('');
      }
      return state;
    } catch (problem) {
      if (!next.signal.aborted) setCanvasError(apiMessage(problem, '无法读取工作流画布。'));
    }
  }, [workflowId]);

  useEffect(() => {
    const timer = setTimeout(() => void refresh(), 0);
    const onVisible = () => {
      if (document.visibilityState === 'visible') void refresh();
    };
    document.addEventListener('visibilitychange', onVisible);
    return () => {
      clearTimeout(timer);
      controller.current?.abort();
      document.removeEventListener('visibilitychange', onVisible);
    };
  }, [refresh]);

  const polling = canvas?.running;
  useEffect(() => {
    if (!polling) return;
    let stopped = false;
    let timer: ReturnType<typeof setTimeout>;
    async function poll() {
      await refresh();
      if (!stopped) timer = setTimeout(poll, 2000);
    }
    timer = setTimeout(poll, 2000);
    return () => { stopped = true; clearTimeout(timer); };
  }, [polling, refresh]);

  const node = canvas?.nodes.find(item => item.id === wanted) ??
    (wanted?.startsWith('working:') ? [...(canvas?.nodes ?? [])].reverse().find(item => item.run_id === wanted.slice(8)) : undefined) ??
    canvas?.nodes.find(item => item.id === canvas.default_node);
  const parent = canvas?.nodes.find(item => item.id === node?.parent_id);
  const select = (id: string) => setParams({ node: id }, { replace: true });
  const onUpdated = (id?: string) => {
    if (id) select(id);
    void refresh();
  };

  if (!canvas || !node) return <>
    <Link className="back-link" to="/content"><StudioIcon name="back" />工作流列表</Link>
    <section className="surface">
      {canvasError ? <ErrorState message={canvasError} onRetry={() => void refresh()} />
        : <LoadingSkeleton label="正在加载工作流…" />}
    </section>
  </>;

  return <>
    <Link className="back-link" to="/content"><StudioIcon name="back" />工作流列表</Link>
    <header className="page-heading">
      <div><h1>{canvas.title}</h1><p>{canvas.selected_topic ? '已选主题 · ' + canvas.selected_topic : '图文生产工作台'}</p></div>
      <span role="status"><ContentStatus status={node.status} /></span>
    </header>
    <ContentCanvas nodes={canvas.nodes} selected={node.id} onSelect={item => select(item.id)} />
    {canvasError && <p className="form-error page-error" role="alert">{canvasError}</p>}
    <ContentNodeDetail key={node.id} rootId={workflowId} node={node} parent={parent} onSelect={select} onUpdated={onUpdated} />
  </>;
}

function canPlanImages(node?: CanvasNode): node is CanvasNode & { article_id: string } {
  return !!node?.article_id && (node.can_plan_images ?? node.status === 'approved');
}

function ContentNodeDetail({ rootId, node, parent, onSelect, onUpdated }: {
  rootId: string;
  node: CanvasNode;
  parent?: CanvasNode;
  onSelect: (id: string) => void;
  onUpdated: (id?: string) => void;
}) {
  const { run_id: workflowId, kind, number } = node;
  const [planTarget, setPlanTarget] = useState<string>();
  const [comparison, setComparison] = useState<Article>();
  const [comparing, setComparing] = useState(false);
  const [confirmCancel, setConfirmCancel] = useState(false);
  const [loadAttempt, setLoadAttempt] = useState(0);
  const [notice, setNotice] = useState('');
  const [snapshot, setSnapshot] = useState<ContentSnapshot>();
  const [error, setError] = useState('');
  const [selected, setSelected] = useState('');
  const [feedback, setFeedback] = useState('');
  const [rejecting, setRejecting] = useState(false);
  const [busy, setBusy] = useState('');
  useUnsavedChanges(rejecting && !!feedback.trim());
  const [stream, setStream] = useState<{ version: number; text: string }>();
  const [history, setHistory] = useState<ContentHistory[]>();
  const [historyOpen, setHistoryOpen] = useState(false);
  const [historyError, setHistoryError] = useState('');
  const [historyRevision, setHistoryRevision] = useState(0);
  const actionController = useRef<AbortController | null>(null);
  const attempt = useRef<{ fingerprint: string; key: string } | undefined>(undefined);
  const historyNode = kind === 'images' && parent?.kind === 'article' ? parent : node;
  const historyRunId = historyNode.run_id;
  const reviewFrame = useRef<number>(undefined);

  const refresh = useCallback(async (signal: AbortSignal) => {
    const next = await service.snapshot(workflowId, signal, { kind, number });
    if (!signal.aborted) setSnapshot(next);
    return next;
  }, [workflowId, kind, number]);

  useEffect(() => {
    const controller = new AbortController();
    void refresh(controller.signal).catch(problem => {
      if (!controller.signal.aborted) setError(apiMessage(problem, '无法加载这个工作流。'));
    });
    return () => {
      controller.abort();
      actionController.current?.abort();
      if (reviewFrame.current !== undefined) cancelAnimationFrame(reviewFrame.current);
    };
  }, [refresh, loadAttempt]);

  const status = snapshot?.run.status;
  const active = node.active && status !== undefined && activeContent.has(status);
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
    void service.history(historyRunId, controller.signal).then(items => {
      if (!controller.signal.aborted) {
        setHistory(items);
        setHistoryError('');
      }
    }).catch(() => { if (!controller.signal.aborted) setHistoryError('审核历史暂时不可用。'); });
    return () => controller.abort();
  }, [historyOpen, historyRevision, historyRunId]);

  async function runAction(label: string, fingerprint: string, execute: (key: string, signal: AbortSignal) => Promise<void | string>) {
    if (actionController.current) return false;
    const controller = new AbortController();
    actionController.current = controller;
    if (attempt.current?.fingerprint !== fingerprint) attempt.current = { fingerprint, key: crypto.randomUUID() };
    setBusy(label);
    setError('');
    setNotice('');
    setStream(undefined);
    try {
      const nextId = await execute(attempt.current.key, controller.signal);
      await refresh(controller.signal);
      if (!controller.signal.aborted) {
        attempt.current = undefined;
        setSelected('');
        setFeedback('');
        setRejecting(false);
        setPlanTarget(undefined);
        setHistoryRevision(value => value + 1);
        onUpdated(nextId || undefined);
        return true;
      }
    } catch (problem) {
      if (controller.signal.aborted) return false;
      setError(apiMessage(problem, '操作失败，请刷新工作流后重试。'));
      const latest = await refresh(controller.signal).catch(() => undefined);
      if (latest && (latest.run.status !== status || latest.run.topic_round !== snapshot?.run.topic_round ||
          latest.run.article_version !== snapshot?.run.article_version)) {
        setSelected('');
        setRejecting(false);
        setHistoryRevision(value => value + 1);
      }
      onUpdated();
    } finally {
      if (!controller.signal.aborted) {
        setBusy('');
        setStream(undefined);
      }
      if (actionController.current === controller) actionController.current = null;
    }
    return false;
  }

  function submitReview(decision: Review) {
    let output: { version: number; text: string } | undefined;
    void runAction(decision.action === 'approve' ? '正在提交通过…' : '正在提交驳回…',
      JSON.stringify(decision), async (key, signal) => {
        try {
          await service.review(workflowId, decision, key, (text, version) => {
            if (signal.aborted) return;
            output = { version, text: (output?.version === version ? output.text : '') + text };
            if (reviewFrame.current !== undefined) return;
            reviewFrame.current = requestAnimationFrame(() => {
              reviewFrame.current = undefined;
              if (!signal.aborted) setStream(output);
            });
          }, signal);
        } finally {
          if (reviewFrame.current !== undefined) cancelAnimationFrame(reviewFrame.current);
          reviewFrame.current = undefined;
        }
      }).then(saved => {
        if (saved) setNotice(decision.action === 'approve' ? '审核通过。' : '已记录驳回意见。');
      });
  }

  if (!snapshot) return <section className="surface">
    {error ? <ErrorState message={error} onRetry={() => { setError(''); setLoadAttempt(value => value + 1); }} />
      : <LoadingSkeleton label="正在读取节点…" />}
  </section>;

  const { run, topics, article, images } = snapshot;
  const topicReview = node.active && kind === 'topics' && run.status === 'topic_review_pending' && number === run.topic_round;
  const articleReview = node.active && kind === 'article' && run.status === 'article_review_pending' && number === run.article_version;
  const topicRound = run.topic_round;
  const articleVersion = article?.article_version ?? run.article_version;
  const canForkTopic = kind === 'topics' && !!number && !topicReview;
  const canForkArticle = kind === 'article' && !!node.article_id && !articleReview;
  const planOption = kind === 'article' ? node : kind === 'images' && !active ? parent : undefined;
  const planSource = [planOption, parent].filter(canPlanImages).find(item => item.article_id === planTarget);
  const canCompare = kind === 'article' && parent?.kind === 'article' && !!parent.number;
  const title = run.topic_direction ?? run.request?.topic_direction ?? '图文工作流';
  const canCancel = node.active && (active || topicReview || articleReview || run.status === 'partial_failed' || run.status === 'failed');
  const canGenerate = kind === 'images' && run.status === 'visual_review_pending';
  const canRetry = kind === 'images' && run.failed_node === 'generate_images' &&
    (canGenerate || run.status === 'failed' || run.status === 'partial_failed');
  const canRetryVisuals = kind === 'images' && run.status === 'failed' && run.failed_node === 'extract_visuals';
  const selectedIsCurrent = topics.some(topic => topic.id === selected);
  const hasReview = (topicReview && Boolean(topicRound)) || (articleReview && Boolean(articleVersion && article));
  const nodeHistory = historyNode.kind === 'article' && historyNode.number
    ? history?.filter(item => item.stage === 'article_review' && item.data?.article_version === historyNode.number)
    : history;

  function comparisonColumn(draft: Article, source?: CanvasNode) {
    const version = 'V' + (draft.display_version ?? draft.article_version);
    return <section>
      <div className="content-node-toolbar">
        <h3>{version}</h3>
        {canPlanImages(source) && <button type="button" className="btn-quiet"
          aria-expanded={planTarget === source.article_id} disabled={Boolean(busy) || rejecting}
          onClick={() => setPlanTarget(source.article_id)}>为 {version} 新建配图方案</button>}
      </div>
      <ArticleBody text={draft.content} />
    </section>;
  }

  return (
    <div className="detail-grid panel-enter">
      <section className="surface work-panel" data-review={hasReview}>
        <header className="section-heading">
          <div className="content-node-head">
            <h2>{stream ? '正在生成文章' : kind === 'topics' ? '候选选题' : articleReview ? '文章草稿'
              : kind === 'article' && article ? (node.status === 'approved' ? '已通过的文章' : '文章版本') : node.title}</h2>
            {kind === 'topics' && number && <span className="version-tag">第 {number} 轮</span>}
            {article && !stream && <span className="version-tag">V{article.display_version ?? article.article_version}</span>}
          </div>
          {canCompare && <button className="btn-quiet" type="button" aria-pressed={!!comparison} disabled={comparing}
            onClick={() => {
              if (comparison) { setComparison(undefined); return; }
              if (!parent?.number) return;
              setComparing(true);
              void contentCanvasApi.article(parent.run_id, parent.number).then(setComparison)
                .catch(problem => setError(apiMessage(problem, '无法读取上一版文章。')))
                .finally(() => setComparing(false));
            }}>{comparing ? '正在读取上一版…' : comparison ? '关闭版本对照' : '与 V' + parent?.version + ' 对照'}</button>}
          {kind === 'images' && parent?.article_id && <button className="btn-quiet" type="button"
            onClick={() => onSelect(parent.id)}>查看来源{parent.title}</button>}
        </header>
        <div className="work-body">
          {stream ? <ArticleBody text={stream.text} /> : kind === 'topics' && number ?
            <fieldset className="choice-list">
              <legend className="sr-only">从候选中选择一项</legend>
              {!topics.length && <p className="muted">当前轮次暂无候选，请刷新工作流。</p>}
              {topics.map((topic, index) => <label className="choice-row" key={topic.id}>
                {topicReview && <input type="radio" name="selected-topic" value={topic.id} checked={selected === topic.id} disabled={Boolean(busy)}
                  onChange={() => setSelected(topic.id)} />}
                <span><small>候选 {index + 1}</small>{topic.title}</span>
              </label>)}
            </fieldset> : kind === 'article' && article && !active ?
            comparison ? <div className="article-compare panel-enter">
              {comparisonColumn(comparison, parent)}
              {comparisonColumn(article, node)}
            </div> : <ArticleBody text={article.content} /> :
            images.length ? <>
              {images.some(item => item.status === 'planned') && <p className="muted image-review-help">
                审核下方视觉方案，点击「生图」只生成该方案对应的一张图，可能消耗生图模型额度。
              </p>}
              <div className="image-results">{images.map(item => {
                const id = item.image_item_id ?? item.id;
                const label = `视觉方案 ${item.index + 1}`;
                return <div className="result-tile" key={id ?? 'historical:' + item.index}>
                  <ImagePreview item={item} />
                  <strong>{item.reused ? '历史沿用图片' : label}</strong>
                  {item.visual_point && <p>{item.visual_point}</p>}
                  <span className="muted">{item.status === 'planned' ? '待审核' : item.status === 'completed'
                    ? item.asset_id ? '已归档' : '素材已不可用'
                    : item.status === 'failed' ? item.error_stage === 'storage' ? '归档失败'
                      : item.error_stage === 'download' ? '下载失败' : '生成失败'
                    : item.status === 'cancelled' ? '已取消' : '处理中'}</span>
                  {item.status === 'planned' && id && <button type="button" className="btn-primary"
                    aria-label={`为${label}生图`} disabled={!canGenerate || Boolean(busy)} onClick={() => {
                      void runAction('正在提交生图…', 'generate:' + id, (key, signal) => service.generateImage(workflowId, id, key, signal));
                    }}>生图</button>}
                  {item.status === 'completed' && item.asset_id && <Link className="btn-quiet" to={'/assets/' + item.asset_id}>在素材中心查看</Link>}
                  {canRetry && item.status === 'failed' && id && <button className="btn-quiet" disabled={Boolean(busy)} onClick={() => {
                    void runAction('正在重试配图…', 'retry:' + id, (key, signal) => service.retry(workflowId, [id], key, signal));
                  }}>重试此图</button>}
                </div>;
              })}</div>
            </> : kind === 'images' && run.status === 'completed' ?
            <p className="muted">这套方案没有配图。</p> : <div className="stage-note" role="status">
              <strong>{contentStatuses[run.status] ?? run.status}</strong>
              <p>{run.error ?? (active ? '工作流仍在运行，可离开页面后回来查看。' : '当前没有可展示的配图。')}</p>
            </div>}
          {kind === 'images' && images.length > 0 && run.error && <p className="form-error" role="alert">{run.error}</p>}
          {error && <p className="form-error" role="alert">{error}</p>}
          <div aria-live="polite" aria-atomic="true">
            {(busy || notice) && <p className="inline-feedback">{busy || notice}</p>}
          </div>
          {rejecting && (hasReview || canForkArticle) && <label className="form-stack review-feedback panel-enter">修改意见
            <textarea autoFocus rows={3} maxLength={2000} value={feedback} disabled={Boolean(busy)}
              onChange={event => setFeedback(event.target.value)} placeholder="说明希望调整的内容" />
          </label>}
          {planSource && <ContentImagePlan key={planSource.article_id} sourceTitle={planSource.title}
            busy={Boolean(busy)} onClose={() => setPlanTarget(undefined)} onSubmit={count => {
              void runAction('正在提交视觉方案提炼…', JSON.stringify({ articleId: planSource.article_id, count }), (key, signal) =>
                contentCanvasApi.imagePlan(rootId, planSource.article_id, count, key, signal));
            }} />}
        </div>
        {(hasReview || canRetryVisuals || canCancel || canForkTopic || canForkArticle || canPlanImages(planOption)) && <footer className="form-actions">
          {canForkTopic && number && <button className="btn-primary" disabled={Boolean(busy)} onClick={() => {
            void runAction('正在新建选题分支…', 'topic:' + number, (key, signal) =>
              contentCanvasApi.forkTopic(rootId, workflowId, number, key, signal));
          }}>从此轮选题继续</button>}
          {canForkArticle && (rejecting ? <>
            <button className="btn-secondary" disabled={Boolean(busy)} onClick={() => setRejecting(false)}>取消</button>
            <button className="btn-primary" disabled={Boolean(busy) || !feedback.trim()} onClick={() => {
              const articleId = node.article_id!;
              void runAction('正在新建文章分支…', 'article:' + feedback.trim(), (key, signal) =>
                contentCanvasApi.forkArticle(rootId, articleId, feedback.trim(), key, signal));
            }}>提交意见并改写</button>
          </> : <button className="btn-secondary" disabled={Boolean(busy)} onClick={() => {
            setPlanTarget(undefined); setRejecting(true);
          }}>从此版本续改</button>)}
          {canPlanImages(planOption) && !planSource && !rejecting && <button className="btn-primary" disabled={Boolean(busy)}
            onClick={() => setPlanTarget(planOption.article_id)}>{kind === 'images' ? '重新提炼视觉方案' : '新建配图方案'}</button>}
          {canRetryVisuals && <button className="btn-primary" disabled={Boolean(busy)} onClick={() => {
            void runAction('正在重试配图描述…', 'retry-visuals', (key, signal) => service.retryVisuals(workflowId, key, signal));
          }}>重试配图描述</button>}
          {canCancel && !rejecting && <button className="btn-quiet" type="button" disabled={Boolean(busy)} onClick={() => { setError(''); setConfirmCancel(true); }}>取消工作流</button>}
          {hasReview && (rejecting ? <>
            <button className="btn-secondary" disabled={Boolean(busy)} onClick={() => setRejecting(false)}>返回审核</button>
            <button className="btn-primary" disabled={Boolean(busy) || !feedback.trim()} onClick={() => {
              if (topicReview && topicRound) submitReview({ stage: 'topic_review', action: 'reject', data: { topic_round: topicRound, feedback: feedback.trim() } });
              if (articleReview && articleVersion) submitReview({ stage: 'article_review', action: 'reject', data: { article_version: articleVersion, feedback: feedback.trim() } });
            }}>提交修改意见</button>
          </> : <>
            <button className="btn-secondary" disabled={Boolean(busy)} onClick={() => {
              setPlanTarget(undefined); setRejecting(true);
            }}>{topicReview ? '驳回重做' : '驳回重写'}</button>
            <button className="btn-primary" disabled={Boolean(busy) || (topicReview && !selectedIsCurrent)} onClick={() => {
              if (topicReview && topicRound) submitReview({ stage: 'topic_review', action: 'approve', data: { topic_round: topicRound, selected_topic_id: selected } });
              if (articleReview && articleVersion) submitReview({ stage: 'article_review', action: 'approve', data: { article_version: articleVersion } });
            }}>{topicReview ? '通过并生成文章' : '通过并保存文章'}</button>
          </>)}
        </footer>}
      </section>
      <ConfirmDialog open={confirmCancel} title="取消当前工作流？" confirmLabel="确认取消" pendingLabel="正在取消…"
        pending={!!busy} error={confirmCancel ? error : undefined} onClose={() => setConfirmCancel(false)}
        onConfirm={() => void runAction('正在取消…', 'cancel', (key, signal) => service.cancel(workflowId, key, signal))
          .then(saved => { if (saved) setConfirmCancel(false); })} />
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
          {node.feedback && <dl className="reference-list"><div><dt>本次修改意见</dt><dd>{node.feedback}</dd></div></dl>}
          <details className="form-disclosure" onToggle={event => setHistoryOpen(event.currentTarget.open)}>
            <summary>{historyNode.version ? `V${historyNode.version} 审核历史` : '审核历史'}</summary>
            {historyError ? <p role="status">{historyError}</p> : !nodeHistory ? <p>正在读取…</p> : nodeHistory.length === 0 ? <p>暂无审核记录</p> :
              <dl className="reference-list audit-timeline">
                {nodeHistory.map((item, index) => <Fragment key={item.id ?? index}><div>
                  <dt>{item.stage === 'topic_review' ? '选题' : '文章'} · {item.action === 'approve' ? '通过' : '驳回'}</dt>
                  {item.data?.feedback && <dd>{item.data.feedback}</dd>}
                  {item.created_at && <dd><time dateTime={item.created_at}>{formatCreatedAt(item.created_at)}</time></dd>}
                </div></Fragment>)}
              </dl>}
          </details>
        </div>
      </aside>
    </div>
  );
}
