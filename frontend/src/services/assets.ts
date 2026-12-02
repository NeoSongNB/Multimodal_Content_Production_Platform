import axios from 'axios';
import api from './api';

export type AssetCategory = 'upload' | 'video_clip' | 'cover' | 'illustration';
export type AssetType = 'video' | 'image';

export interface Asset {
  id: string;
  filename: string;
  mime_type: string;
  size_bytes: number;
  media_type: AssetType;
  category: AssetCategory;
  title: string;
  description: string;
  tags: string[];
  folder_id: string | null;
  source_clip_id?: string | null;
  status: 'active' | 'trashed';
  created_at: string;
}

export interface AssetDetail extends Asset {
  relations: { related_type: string; related_id: string; relation_type: string }[];
}

export interface AssetFolder {
  id: string;
  name: string;
  parent_id: string | null;
}

interface AssetPage {
  items: Asset[];
  total: number;
  page_size: number;
}

export function assetError(error: unknown) {
  const detail = axios.isAxiosError(error) ? error.response?.data?.detail : null;
  if (typeof detail === 'string') return detail;
  if (Array.isArray(detail)) return '请检查表单内容和文件格式';
  return error instanceof Error ? error.message : '操作失败，请重试';
}

export async function listAssets(params: Record<string, string | number | boolean | undefined> = {}, trash = false) {
  return (await api.get<AssetPage>(trash ? '/assets/trash' : '/assets', { params })).data;
}

export interface AssetArticleMatch {
  workflow_id: string;
  title: string;
  version: number;
  excerpt: string;
}

export async function matchAssetArticles(keyword: string, signal: AbortSignal) {
  return (await api.get<AssetArticleMatch[]>('/asset-articles', { params: { keyword }, signal })).data;
}

export async function getMatchedArticle(article: AssetArticleMatch) {
  return (await api.get<{ content: string }>('/content-workflows/' + article.workflow_id + '/article',
    { params: { version: article.version } })).data.content;
}

export async function getClipAssets(taskId: string, signal?: AbortSignal) {
  return (await api.get<Record<string, string>>('/video-tasks/' + taskId + '/clip-assets', { signal })).data;
}

export async function getAsset(id: string) {
  return (await api.get<AssetDetail>('/assets/' + id)).data;
}

export async function getAssetUrl(id: string, download = false, signal?: AbortSignal) {
  return (await api.get<{ url: string }>(['/assets', id, download ? 'download' : 'preview'].join('/'), { signal })).data.url;
}

export async function folders() {
  return (await api.get<AssetFolder[]>('/folders')).data;
}

export async function moveAssets(assetIds: string[], folderId: string | null) {
  await api.post('/assets/batch-move', { asset_ids: assetIds, folder_id: folderId });
}

export interface UploadJob {
  file: Blob;
  filename: string;
  key: string;
  clipId?: string;
  title?: string;
  description?: string;
  tags?: string[];
  folderId?: string;
  mime?: string;
  uploadId?: string;
  uploaded?: boolean;
}

type Session =
  | { upload_id: string; status: 'pending'; upload_url: string; required_headers: Record<string, string> }
  | { upload_id: string; status: 'completed'; asset_id: string };

export async function archiveFile(job: UploadJob, update: (status: string) => void) {
  if (!job.uploaded) {
    update('申请上传');
    const extension = job.filename.split('.').at(-1)?.toLowerCase() ?? '';
    const mime = job.mime || job.file.type || ({ mp4: 'video/mp4', png: 'image/png', jpg: 'image/jpeg', jpeg: 'image/jpeg', webp: 'image/webp' } as Record<string, string>)[extension];
    if (!mime) throw new Error('请选择 MP4、PNG、JPEG 或 WebP 文件');
    const { data } = await api.post<Session>('/assets/uploads', {
      filename: job.filename,
      size_bytes: job.file.size,
      mime_type: mime,
      media_type: mime === 'video/mp4' ? 'video' : 'image',
      source_clip_id: job.clipId,
      category: job.clipId ? 'video_clip' : 'upload',
      title: job.title ?? '',
      description: job.description,
      tags: job.tags,
      folder_id: job.folderId,
    }, { headers: { 'Idempotency-Key': job.key } });
    job.uploadId = data.upload_id;
    if (data.status === 'completed') return { id: data.asset_id };
    update('上传文件');
    const response = await fetch(data.upload_url, {
      method: 'PUT', body: job.file, headers: data.required_headers, credentials: 'omit',
    });
    if (!response.ok) throw new Error('对象上传失败（' + response.status + '）');
    job.uploaded = true;
  }
  update('确认归档');
  const { data } = await api.post<Asset>(['/assets/uploads', job.uploadId, 'complete'].join('/'), null, { timeout: 120000 });
  return data;
}

export const categoryName: Record<AssetCategory, string> = {
  upload: '手动上传', video_clip: '视频片段', cover: '文章封面', illustration: '文章配图',
};
