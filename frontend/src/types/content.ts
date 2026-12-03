export const contentStatuses = {
  pending: '等待处理',
  generating_topics: '正在生成选题',
  regenerating_topics: '正在重做选题',
  topic_review_pending: '待审核选题',
  writing_article: '正在撰写文章',
  rewriting_article: '正在重写文章',
  article_review_pending: '待审核文章',
  approving_article: '正在确认文章审核',
  extracting_visuals: '正在提炼视觉要点',
  visual_review_pending: '待审核视觉方案',
  generating_images: '正在生成配图',
  persisting_assets: '正在归档配图',
  completed: '已完成',
  partial_failed: '部分配图失败',
  failed: '失败',
  cancelled: '已取消',
} as const;

export type ContentStatus = keyof typeof contentStatuses;
export const activeContent = new Set<ContentStatus>([
  'pending', 'generating_topics', 'regenerating_topics', 'writing_article', 'rewriting_article',
  'approving_article', 'extracting_visuals', 'generating_images', 'persisting_assets',
]);

export interface ContentInput {
  topic_direction: string;
  topic_count: number;
  article_length: { min_words: number; max_words: number };
  target_platform?: string;
  article_tone?: string;
  video_task_id?: string;
  clip_ids?: string[];
  reference_asset_ids?: string[];
}

export interface ContentRun {
  workflow_id: string;
  topic_direction?: string;
  request?: ContentInput;
  status: ContentStatus;
  created_at?: string;
  topic_round?: number;
  article_version?: number;
  selected_topic?: string;
  failed_node?: string;
  error?: string;
}

export interface Topic {
  id: string;
  title: string;
}

export interface Article {
  article_version: number;
  display_version?: number;
  article_id?: string;
  content: string;
}

export interface ImageResult {
  id?: string;
  image_item_id?: string;
  index: number;
  visual_point?: string;
  status: 'planned' | 'pending' | 'generating' | 'completed' | 'failed' | 'cancelled';
  error_stage?: string;
  asset_id?: string;
  preview_url?: string;
  reused?: boolean;
}

export interface ContentHistory {
  id?: string;
  created_at?: string;
  stage: Review['stage'];
  action: Review['action'];
  data?: { topic_round?: number; article_version?: number; feedback?: string };
}

export type Review =
  | { stage: 'topic_review'; action: 'approve'; data: { topic_round: number; selected_topic_id: string } }
  | { stage: 'topic_review'; action: 'reject'; data: { topic_round: number; feedback: string } }
  | { stage: 'article_review'; action: 'approve'; data: { article_version: number } }
  | { stage: 'article_review'; action: 'reject'; data: { article_version: number; feedback: string } };

export interface ContentSnapshot {
  run: ContentRun;
  topics: Topic[];
  article: Article | null;
  images: ImageResult[];
}

export interface ContentService {
  list(page: number, signal: AbortSignal): Promise<{ items: ContentRun[]; total: number; page_size: number }>;
  create(input: ContentInput, key: string, signal: AbortSignal): Promise<ContentRun>;
  snapshot(id: string, signal?: AbortSignal, scope?: NodeScope): Promise<ContentSnapshot>;
  review(id: string, decision: Review, key: string, onToken: (text: string, version: number) => void, signal: AbortSignal): Promise<void>;
  history(id: string, signal: AbortSignal): Promise<ContentHistory[]>;
  generateImage(id: string, imageItemId: string, key: string, signal: AbortSignal): Promise<void>;
  retry(id: string, ids: string[], key: string, signal: AbortSignal): Promise<void>;
  retryVisuals(id: string, key: string, signal: AbortSignal): Promise<void>;
  cancel(id: string, key: string, signal: AbortSignal): Promise<void>;
}

export interface NodeScope {
  kind: 'topics' | 'article' | 'images';
  number?: number;
}

export interface CanvasNode extends NodeScope {
  id: string;
  run_id: string;
  parent_id?: string | null;
  article_id?: string;
  version?: number;
  title: string;
  subtitle?: string | null;
  feedback?: string;
  status: ContentStatus | 'approved' | 'saved';
  can_plan_images?: boolean;
  active: boolean;
}

export interface CanvasState {
  title: string;
  selected_topic?: string;
  nodes: CanvasNode[];
  default_node?: string;
  running: boolean;
}
