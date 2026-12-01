import api, { authenticatedFetch } from './api';
import { readEventStream } from './eventStream';
import type { Article, CanvasState, ContentHistory, ContentRun, ContentService, ImageResult, ReusableImage, Topic } from '../types/content';

const base = '/content-workflows';
const pageSize = 20;
const idPath = (id: string) => base + '/' + encodeURIComponent(id);
const writeHeaders = (key: string) => ({ 'Idempotency-Key': key });

export const contentApi: ContentService = {
  async list(page, signal) {
    const { data } = await api.get<{ items: ContentRun[]; total: number; page_size: number }>(base, {
      params: { page, page_size: pageSize }, signal,
    });
    return data;
  },

  async create(input, key, signal) {
    const { data } = await api.post<ContentRun>(base, input, { headers: writeHeaders(key), signal });
    return data;
  },

  async snapshot(id, signal, scope) {
    const path = idPath(id);
    const { data: run } = await api.get<ContentRun>(path, { signal });
    const hasTopics = scope ? scope.kind === 'topics' && Boolean(scope.number) : run.status === 'topic_review_pending';
    const hasArticle = scope ? scope.kind === 'article' && Boolean(scope.number ?? run.article_version) : Boolean(run.article_version) && !hasTopics;
    const hasOutputs = scope ? scope.kind === 'images' : ['generating_images', 'persisting_assets', 'completed', 'partial_failed', 'cancelled'].includes(run.status) ||
      (run.status === 'failed' && run.failed_node === 'generate_images');

    const [topics, article, images] = await Promise.all([
      hasTopics ? api.get<Topic[] | { topic_candidates: Topic[]; topic_round?: number }>(path + '/topics', { signal, params: { round: scope?.number } }).then(({ data }) => {
        if (Array.isArray(data)) return data;
        if (!scope) run.topic_round = data.topic_round ?? run.topic_round;
        return data.topic_candidates ?? [];
      }) : [],
      hasArticle ? api.get<Article | { article_version: number; article_content: string }>(path + '/article', { signal, params: { version: scope?.number } }).then(({ data }) =>
        'article_content' in data ? { article_version: data.article_version, content: data.article_content } : data) : null,
      hasOutputs ? api.get<{ image_generation_items?: ImageResult[]; images?: ImageResult[] }>(path + '/outputs', { signal })
        .then(({ data }) => data.image_generation_items ?? data.images ?? []) : [],
    ]);
    return { run, topics, article, images };
  },

  async review(id, decision, key, onToken, signal) {
    const stream = (decision.stage === 'topic_review' && decision.action === 'approve') ||
      (decision.stage === 'article_review' && decision.action === 'reject');
    const path = idPath(id) + '/resume';
    if (!stream) {
      await api.post(path, decision, { headers: writeHeaders(key), params: { defer_images: decision.stage === 'article_review' }, timeout: 0, signal });
      return;
    }

    const response = await authenticatedFetch(path + '/stream', {
      method: 'POST', headers: { ...writeHeaders(key), 'Content-Type': 'application/json', Accept: 'text/event-stream' },
      body: JSON.stringify(decision), signal,
    });
    if (!response.ok) {
      const data = await response.json().catch(() => ({})) as { detail?: unknown };
      throw new Error(typeof data.detail === 'string' ? data.detail : '无法提交审核，请刷新工作流。');
    }
    let done = false;
    await readEventStream(response, (_event, payload) => {
      const { type, data } = JSON.parse(payload) as {
        type: string; data?: { content?: string; article_version?: number; message?: string };
      };
      if (type === 'llm_token' && data?.content && typeof data.article_version === 'number') {
        onToken(data.content, data.article_version);
      }
      if (type === 'done') done = true;
      if (type === 'error') throw new Error(data?.message || '文章生成中断。');
    });
    if (!done) throw new Error('文章连接已断开，正在恢复工作流状态。');
  },

  async history(id, signal) {
    const { data } = await api.get<ContentHistory[] | { items: ContentHistory[] }>(idPath(id) + '/history', { signal });
    return Array.isArray(data) ? data : data.items;
  },

  async retry(id, ids, key, signal) {
    await api.post(idPath(id) + '/retry', ids.length ? { image_item_ids: ids } : {}, {
      headers: writeHeaders(key), timeout: 0, signal,
    });
  },

  async retryVisuals(id, key, signal) {
    await api.post(idPath(id) + '/retry-visuals', {}, { headers: writeHeaders(key), signal });
  },

  async cancel(id, key, signal) {
    await api.delete(idPath(id), { headers: writeHeaders(key), signal });
  },
};

async function createBranch(id: string, action: string, body: object, key: string, signal: AbortSignal) {
  const { data } = await api.post<{ node_id: string }>(idPath(id) + '/' + action, body, {
    headers: writeHeaders(key), signal,
  });
  return data.node_id;
}

export const contentCanvasApi = {
  async read(id: string, signal?: AbortSignal) {
    return (await api.get<CanvasState>(idPath(id) + '/canvas', { signal })).data;
  },
  async article(id: string, version: number, signal?: AbortSignal) {
    return (await api.get<Article>(idPath(id) + '/article', { params: { version }, signal })).data;
  },
  async reusable(id: string, signal?: AbortSignal) {
    return (await api.get<ReusableImage[]>(idPath(id) + '/reusable-images', { signal })).data;
  },
  forkTopic(id: string, source: string, round: number, key: string, signal: AbortSignal) {
    return createBranch(id, 'fork-topic', { source_run_id: source, topic_round: round }, key, signal);
  },
  forkArticle(id: string, articleId: string, feedback: string, key: string, signal: AbortSignal) {
    return createBranch(id, 'fork-article', { article_id: articleId, feedback }, key, signal);
  },
  imagePlan(id: string, articleId: string, slots: (string | null)[], key: string, signal: AbortSignal) {
    return createBranch(id, 'image-plans', { article_id: articleId, slots }, key, signal);
  },
};
