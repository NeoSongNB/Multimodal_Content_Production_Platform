import api, { apiStatus, uploadAudio } from './api';
import type { AnalysisMode, TaskCreate } from './api';
import { extractVisualInputs, type FrameLimits } from './videoInputExtractor';

export async function prepareVideoTask(
  file: File, mode: Exclude<AnalysisMode, 'audio_only'>, range: { startMs: number; endMs?: number },
  signal: AbortSignal, progress: (phase: 'extracting' | 'uploading', value: number | undefined, message: string) => void,
): Promise<TaskCreate> {
  const { data: limits } = await api.get<FrameLimits>('/uploads/video-inputs/limits', { signal });
  const media = await extractVisualInputs(file, mode, limits, range, signal,
    (_value, message) => progress('extracting', undefined, message));
  progress('uploading', 0, '正在开启私有分析输入会话');
  const base = '/uploads/video-inputs';
  const { data: session } = await api.post<{input_id: string}>(base, {
    analysis_mode: mode, video_filename: file.name, source_duration_ms: media.sourceDurationMs,
    range_start_ms: media.startMs, range_duration_ms: media.endMs - media.startMs, expected_frames: media.frames.length,
  }, { signal });
  const url = base + '/' + session.input_id;
  const audioBytes = media.audio?.blob.size ?? 0;
  const totalBytes = audioBytes + media.frames.reduce((total, frame) => total + frame.blob.size, 0);
  const percent = (sentBytes: number) => totalBytes ? Math.floor(100 * sentBytes / totalBytes) : undefined;
  const audio = media.audio ? await uploadAudio(media.audio.blob, media.audio.filename,
    value => progress('uploading', percent(audioBytes * value / 100), '正在上传 MP3 音频'), signal) : undefined;
  let acknowledgedBytes = audioBytes;
  const retryBatch = async (path: string, payload: FormData | object) => {
    try {
      return await api.post(path, payload, { signal, timeout: 45000 });
    } catch (error) {
      signal.throwIfAborted();
      const status = apiStatus(error);
      if (status && status < 500) throw error;
      return await api.post(path, payload, { signal, timeout: 45000 });
    }
  };
  for (let index = 0; index < media.frames.length; index += limits.upload_batch_frames) {
    const batch = media.frames.slice(index, index + limits.upload_batch_frames);
    const body = new FormData();
    body.append('batch_key', 'batch-' + index);
    body.append('manifest', JSON.stringify(batch.map(({ blob, ...frame }) => {
      body.append('files', blob, frame.frame_key + '.jpg');
      return frame;
    })));
    await retryBatch(url + '/frames', body);
    acknowledgedBytes += batch.reduce((total, frame) => total + frame.blob.size, 0);
    progress('uploading', percent(acknowledgedBytes), '已上传关键帧 ' + (index + batch.length) + ' / ' + media.frames.length);
  }
  progress('uploading', percent(acknowledgedBytes), '正在确认分析输入');
  await retryBatch(url + '/complete', {
    frame_keys: media.frames.map(frame => frame.frame_key), audio_upload_id: audio?.upload_id,
    audio_state: media.audioState, candidate_frames: media.candidates, coverage_limited: media.limited,
    sampling_fallback_segments: media.fallbackSegments,
  });
  progress('uploading', 100, '分析输入已确认');
  return { video_input_id: session.input_id, analysis_mode: mode };
}
