import axios from 'axios';

import type { EditingGuide, TaskClip, TaskDetail, TaskListItem } from '../types/task';
import { normalizeTaskDetailResponse } from '../utils/taskApi';

import { bearerToken, rejectBearer, setSessionToken } from './session';
import { readEventStream } from './eventStream';

const api = axios.create({ baseURL: '/api/v1', timeout: 10000 });

api.interceptors.request.use(async config => {
  const token = await bearerToken();
  if (token) config.headers.Authorization = `Bearer ${token}`;
  return config;
});

api.interceptors.response.use(response => response, (error: unknown) => {
  if (axios.isAxiosError(error) && error.response?.status === 401) {
    const sent = error.config?.headers.Authorization;
    if (typeof sent === 'string' && sent.startsWith('Bearer ')) rejectBearer(sent.slice(7));
  }
  return Promise.reject(error);
});

export function apiStatus(error: unknown) {
  return axios.isAxiosError(error) ? error.response?.status : undefined;
}

export function apiMessage(error: unknown, fallback: string) {
  if (axios.isAxiosError<{ detail?: unknown }>(error)) {
    const detail = error.response?.data?.detail;
    return typeof detail === 'string' && detail !== 'Not Found' ? detail : fallback;
  }
  return error instanceof Error ? error.message : fallback;
}

export async function authenticatedFetch(path: string, init: RequestInit) {
  const token = await bearerToken();
  const headers = new Headers(init.headers);
  if (token) headers.set('Authorization', `Bearer ${token}`);
  const response = await fetch('/api/v1' + path, { ...init, headers });
  if (response.status === 401) rejectBearer(token);
  return response;
}

export async function authenticate(mode: 'login' | 'register', username: string, password: string) {
  const { data } = await api.post<{ access_token: string }>(`/auth/${mode}`, { username, password });
  setSessionToken(data.access_token);
}

export interface TaskCreate {
  audio_upload_id: string;
  video_filename: string;
  video_start_offset?: number;
  video_duration: number;
}

export async function uploadAudio(
  blob: Blob, filename: string, onProgress: (progress: number) => void, signal?: AbortSignal,
) {
  const formData = new FormData();
  formData.append('file', blob, filename);
  const { data } = await api.post<{ upload_id: string }>('/uploads/audio', formData, {
    timeout: 0,
    signal,
    onUploadProgress: event => {
      if (event.total) onProgress(Math.round((event.loaded / event.total) * 100));
    },
  });
  return data;
}

export async function createTask(payload: TaskCreate) {
  const { data } = await api.post<{ task_id: string }>('/video-tasks', payload);
  return data;
}

export async function getTasks(page = 1) {
  const { data } = await api.get<{items: TaskListItem[]; total: number; page_size: number}>('/video-tasks', {
    params: { page, page_size: 20 },
  });
  return data;
}

export async function getTask(taskId: string): Promise<TaskDetail> {
  const { data } = await api.get<TaskDetail>(`/video-tasks/${taskId}`);
  const task = normalizeTaskDetailResponse(data);
  if (task.status === 'completed' && !task.clips.some(clip => clip.is_supplemental)) {
    const { data: extraClips } = await api.post<TaskClip[]>(`/video-tasks/${taskId}/clips/supplemental`);
    task.clips = [...task.clips, ...extraClips];
  }
  return task;
}

export async function getClips(taskId: string) {
  const { data } = await api.get<TaskClip[]>(`/video-tasks/${taskId}/clips`);
  return data;
}

export async function retryTask(taskId: string) {
  const { data } = await api.post<TaskDetail>(`/video-tasks/${taskId}/retry`);
  return normalizeTaskDetailResponse(data);
}

export async function renameTask(taskId: string, videoFilename: string) {
  const { data } = await api.patch<TaskDetail>(`/video-tasks/${taskId}`, { video_filename: videoFilename });
  return normalizeTaskDetailResponse(data);
}

export async function deleteTask(taskId: string) {
  await api.delete(`/video-tasks/${taskId}`);
}

export async function saveClipSelection(taskId: string, clipIds: string[], selected: boolean) {
  const { data } = await api.patch<TaskClip[]>(`/video-tasks/${taskId}/clips/selection`, {
    clip_ids: clipIds, selected,
  });
  return data;
}

export async function saveClip(clipId: string, values: Pick<TaskClip, 'title' | 'suggested_caption' | 'tags'>) {
  const { data } = await api.patch<TaskClip>(`/clips/${clipId}`, values);
  return data;
}

export async function generateViralTitles(clipId: string) {
  const { data } = await api.post<{ clip_id: string; titles: string[] }>(`/clips/${clipId}/title-variants`, null, { timeout: 30000 });
  return data;
}

export async function generateEditingGuide(clipId: string) {
  const { data } = await api.post<{ clip_id: string; editing_guide: EditingGuide }>(`/clips/${clipId}/editing-guide`, null, { timeout: 45000 });
  return data;
}

export interface TranscriptSegment {
  start: number;
  end: number;
  text: string;
}

export async function getTranscript(taskId: string, signal: AbortSignal) {
  const { data } = await api.get<{ segments: TranscriptSegment[] }>(`/video-tasks/${taskId}/transcript`, { signal });
  return data.segments;
}

interface ProgressUpdate {
  status: string;
  progress: number;
  message: string;
  queue_position?: number | null;
}

export async function subscribeTaskProgress(
  taskId: string, onProgress: (update: ProgressUpdate) => void, signal: AbortSignal,
) {
  const response = await authenticatedFetch(`/video-tasks/${taskId}/events`, {
    headers: { Accept: 'text/event-stream' },
    signal,
  });
  if (!response.ok) throw new Error('任务进度连接失败');
  await readEventStream(response, (event, data) => {
    if (event !== 'heartbeat') onProgress(JSON.parse(data) as ProgressUpdate);
  });
}

export default api;
