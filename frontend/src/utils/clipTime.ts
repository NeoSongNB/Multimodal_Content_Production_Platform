import type { TranscriptSegment } from '../services/api';
import type { TaskClip } from '../types/task';

const MIN_SIGNIFICANT_OFFSET_SECONDS = 1;

type TranscriptClip = Pick<TaskClip, 'id' | 'title' | 'start_time' | 'end_time' | 'download_url'>;

interface ClipDisplayRangeInput {
  startTime: number;
  endTime: number;
  videoStartOffset?: number;
  hasGeneratedClip?: boolean;
}

interface ClipDisplayRange {
  startTime: number;
  endTime: number;
}

/**
 * 音频直传模式下，后端存储的时间可能包含视频容器的 PTS 偏移。
 * 展示给剪映裁切时，应换算回从 0 开始的编辑器时间轴。
 */
export function getClipDisplayRange({
  startTime,
  endTime,
  videoStartOffset = 0,
  hasGeneratedClip = false,
}: ClipDisplayRangeInput): ClipDisplayRange {
  if (hasGeneratedClip || videoStartOffset <= MIN_SIGNIFICANT_OFFSET_SECONDS) {
    return { startTime, endTime };
  }

  return {
    startTime: Math.max(0, startTime - videoStartOffset),
    endTime: Math.max(0, endTime - videoStartOffset),
  };
}

export function formatClipTime(seconds: number, showMilliseconds = false): string {
  const safeSeconds = Math.max(0, seconds);
  const milliseconds = Math.round(safeSeconds * 1000);
  const wholeSeconds = Math.floor(showMilliseconds ? milliseconds / 1000 : safeSeconds);
  const h = Math.floor(wholeSeconds / 3600);
  const m = Math.floor((wholeSeconds % 3600) / 60);
  const s = wholeSeconds % 60;
  const minutes = h > 0 ? `${h}:${m.toString().padStart(2, '0')}` : String(m);
  const fraction = showMilliseconds ? `.${(milliseconds % 1000).toString().padStart(3, '0')}` : '';
  return `${minutes}:${s.toString().padStart(2, '0')}${fraction}`;
}

export function formatClipRange(start: number, end: number): string {
  const showMilliseconds = end - start < 1;
  return `${formatClipTime(start, showMilliseconds)} – ${formatClipTime(end, showMilliseconds)}`;
}

export function groupTranscriptByClip(
  transcript: TranscriptSegment[], clips: TranscriptClip[], videoStartOffset: number,
) {
  const lines = transcript.map(({ start, end, text }) => {
    const range = getClipDisplayRange({ startTime: start, endTime: end, videoStartOffset });
    return { start: range.startTime, end: range.endTime, text };
  }).sort((a, b) => a.start - b.start);
  const assigned = new Set<TranscriptSegment>();
  const groups = clips.map(clip => ({
    clip,
    range: getClipDisplayRange({
      startTime: clip.start_time, endTime: clip.end_time, videoStartOffset,
      hasGeneratedClip: Boolean(clip.download_url),
    }),
    lines: [] as TranscriptSegment[],
  })).sort((a, b) => a.range.startTime - b.range.startTime);

  for (const group of groups) {
    for (const line of lines) {
      if (Math.max(line.start, group.range.startTime) < Math.min(line.end, group.range.endTime)) {
        group.lines.push(line);
        assigned.add(line);
      }
    }
  }

  return { groups, unassigned: lines.filter(line => !assigned.has(line)) };
}
