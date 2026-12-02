import type { FFmpeg } from '@ffmpeg/ffmpeg';
import { cleanupFfmpegPaths, createSharedFFmpegRuntime, mountWorkerFile, resolveDefaultCoreUrls, watchAbort } from './ffmpegRuntime';

export interface FrameLimits {
  max_frames: number;
  upload_batch_frames: number;
  frame_bytes: number;
  upload_bytes: number;
  max_edge: number;
  scene_threshold: number;
  interval_seconds: number;
  jpeg_quality: number;
  dhash_distance: number;
}
type Reason = 'first' | 'scene' | 'interval' | 'tail' | 'segment';
interface Candidate {
  timestamp_ms: number;
  width: number;
  height: number;
  dhash: string;
  sample_reason: Reason;
  blob: Blob;
}
export interface PreparedFrame extends Candidate {
  frame_key: string;
  size_bytes: number;
  digest: string;
  coverage_end_ms: number;
}
 const segmentDuration = 30_000;
const tailDuration = 1250;
const seconds = (ms: number) => (ms / 1000).toFixed(3);

export function sampleDistances(first: string, second: string) {
  let difference = BigInt('0x' + first) ^ BigInt('0x' + second);
  let distance = 0;
  while (difference) {
    difference &= difference - 1n;
    distance++;
  }
  return distance;
}

async function imageProperties(blob: Blob, canvas: HTMLCanvasElement) {
  const bitmap = await createImageBitmap(blob);
  try {
    const context = canvas.getContext('2d', { willReadFrequently: true });
    if (!context) throw new Error('无法读取关键帧像素');
    context.drawImage(bitmap, 0, 0, 9, 8);
    const { data } = context.getImageData(0, 0, 9, 8);
    let hash = 0n;
    const gray = (i: number) => data[i * 4] * 299 + data[i * 4 + 1] * 587 + data[i * 4 + 2] * 114;
    for (let row = 0; row < 8; row++) {
      for (let col = 0; col < 8; col++) {
        const left = row * 9 + col;
        hash = (hash << 1n) | BigInt(gray(left) > gray(left + 1));
      }
    }
    return { width: bitmap.width, height: bitmap.height, dhash: hash.toString(16).padStart(16, '0') };
  } finally {
    bitmap.close();
  }
}

async function collectSegment(
  engine: FFmpeg, input: string, folder: string, start: number, end: number,
  limits: FrameLimits, canvas: HTMLCanvasElement, signal: AbortSignal, tailOnly = false,
) {
  const pts = new Map<number, number>();
  const onLog = ({ message }: { message: string }) => {
    const match = message.match(/showinfo.*?\bn:\s*(\d+)\s+pts:\s*-?\d+\s+pts_time:\s*([-+\deE.]+)/);
    if (match) pts.set(Number(match[1]), start + Math.round(Number(match[2]) * 1000));
  };
  engine.on('log', onLog);
  let paths: string[] = [];
  try {
    const interval = limits.interval_seconds;
    const select = tailOnly ? 'eq(n\\,0)' :
      'eq(n\\,0)+gte(t-prev_selected_t\\,' + interval + ')+gt(scene\\,' + limits.scene_threshold +
      ')*gte(t-prev_selected_t\\,1)';
    const scale = 'scale=min(iw\\,' + limits.max_edge + '):min(ih\\,' + limits.max_edge +
      '):force_original_aspect_ratio=decrease:force_divisible_by=2';
    const status = await engine.exec([
      '-ss', seconds(start), '-t', seconds(end - start), '-i', input, '-map', '0:v:0', '-an',
      '-vf', 'select=' + select + ',' + scale + ',showinfo',
      '-fps_mode', 'vfr', '-q:v', String(limits.jpeg_quality), '-threads', '1', folder + '/frame-%05d.jpg',
    ], 30000, { signal });
    signal.throwIfAborted();
    paths = (await engine.listDir(folder, { signal }))
      .filter(node => /^frame-\d{5}\.jpg$/.test(node.name)).map(node => folder + '/' + node.name).sort();
    if (status !== 0 || paths.length !== pts.size) {
      throw new Error('浏览器裁切引擎未返回完整的关键帧与 PTS 对应关系。');
    }
    const candidates: Candidate[] = [];
    let previous = -Infinity;
    for (const [index, path] of paths.entries()) {
      const timestamp = pts.get(index);
      if (timestamp === undefined || !Number.isFinite(timestamp)) throw new Error('关键帧时间戳缺失。');
      if (timestamp < start || timestamp >= end || timestamp <= previous) continue;
      const bytes = await engine.readFile(path, 'binary', { signal });
      if (typeof bytes === 'string' || !bytes.length) throw new Error('关键帧读取失败。');
      const blob = new Blob([new Uint8Array(bytes).buffer], { type: 'image/jpeg' });
      candidates.push({
        blob, timestamp_ms: timestamp, ...await imageProperties(blob, canvas),
        sample_reason: tailOnly ? 'tail' : index === 0 ? start === 0 ? 'first' : 'segment'
          : timestamp - previous >= interval * 1000 - 1 ? 'interval' : 'scene',
      });
      previous = timestamp;
    }
    return candidates;
  } finally {
    engine.off('log', onLog);
    await cleanupFfmpegPaths(engine, { files: paths });
  }
}

function spreadFrames(pool: Candidate[], limit: number, byteLimit: number) {
  const accepted: Candidate[] = [];
  let bytes = 0;
  const count = Math.min(pool.length, limit);
  for (let i = 0; i < count; i++) {
    const index = count > 1 ? Math.round(i * (pool.length - 1) / (count - 1)) : 0;
    const frame = pool[index];
    if (bytes + frame.blob.size > byteLimit) continue;
    if (i > 0 && i < count - 1 && frame.blob.size > (byteLimit - bytes) / (count - i)) continue;
    accepted.push(frame);
    bytes += frame.blob.size;
  }
  return accepted;
}

async function sampleBrowserSegment(
  source: File, start: number, end: number, limits: FrameLimits,
  hashCanvas: HTMLCanvasElement, userSignal: AbortSignal, tail: boolean,
) {
  const video = document.createElement('video');
  const canvas = document.createElement('canvas');
  const url = URL.createObjectURL(source);
  video.muted = true;
  video.playsInline = true;
  video.preload = 'auto';
  video.setAttribute('aria-hidden', 'true');
  video.style.cssText = 'position:fixed;top:0;left:0;width:1px;height:1px;opacity:.01;pointer-events:none';
  document.body.append(video);

  const waitForMetadata = () => new Promise<void>((resolve, reject) => {
    const signal = AbortSignal.any([userSignal, AbortSignal.timeout(5000)]);
    function cleanup() {
      video.removeEventListener('loadedmetadata', loaded);
      video.removeEventListener('error', failed);
      signal.removeEventListener('abort', aborted);
    }
    function loaded() { cleanup(); resolve(); }
    function failed() { cleanup(); reject(new Error('当前浏览器无法原生解码此视频格式。')); }
    function aborted() { cleanup(); reject(signal.reason); }
    if (signal.aborted) return aborted();
    video.addEventListener('loadedmetadata', loaded, { once: true });
    video.addEventListener('error', failed, { once: true });
    signal.addEventListener('abort', aborted, { once: true });
    video.src = url;
  });

  const seek = (time: number) => new Promise<number>((resolve, reject) => {
    const signal = AbortSignal.any([userSignal, AbortSignal.timeout(4500)]);
    if (signal.aborted) {
      reject(signal.reason);
      return;
    }
    const callback = video.requestVideoFrameCallback((_, frame) => {
      signal.removeEventListener('abort', abort);
      resolve(Math.round(frame.mediaTime * 1000));
    });
    function abort() {
      video.cancelVideoFrameCallback(callback);
      reject(signal.reason);
    }
    signal.addEventListener('abort', abort, { once: true });
    video.currentTime = time / 1000;
  });

  try {
    await waitForMetadata();
    const factor = Math.min(1, limits.max_edge / Math.max(video.videoWidth, video.videoHeight));
    canvas.width = Math.max(2, Math.floor(video.videoWidth * factor / 2) * 2);
    canvas.height = Math.max(2, Math.floor(video.videoHeight * factor / 2) * 2);
    const draw = canvas.getContext('2d');
    if (!draw) throw new Error('浏览器无法读取关键帧画面。');
    const captured: Candidate[] = [];
    const step = Math.min(limits.interval_seconds * 1000, 6000);
    for (let target = start; target < end; target += step) {
      userSignal.throwIfAborted();
      const seekTo = Math.min(end - 1, target + 1);
      let stamp = await seek(seekTo);
      if (stamp < start && start + 100 < end) stamp = await seek(start + 100);
      if (stamp < start || stamp >= end || stamp <= (captured.at(-1)?.timestamp_ms ?? -1)) continue;
      draw.drawImage(video, 0, 0, canvas.width, canvas.height);
      const blob = await new Promise<Blob>((resolve, reject) => canvas.toBlob(
        result => result ? resolve(result) : reject(new Error('关键帧编码失败。')), 'image/jpeg',
        Math.max(0.3, 1 - (limits.jpeg_quality - 2) / 37),
      ));
      captured.push({
        blob, ...await imageProperties(blob, hashCanvas), timestamp_ms: stamp,
        sample_reason: tail ? 'tail' : captured.length ? 'interval' : start ? 'segment' : 'first',
      });
      if (tail) break;
    }
    return captured;
  } finally {
    video.removeAttribute('src');
    video.load();
    video.remove();
    URL.revokeObjectURL(url);
    canvas.width = 0;
    canvas.height = 0;
  }
}

export async function extractVisualInputs(
  file: File, mode: 'multimodal' | 'visual_only', limits: FrameLimits,
  range: { startMs: number; endMs?: number }, userSignal: AbortSignal,
  onProgress?: (progress: number, message: string) => void,
) {
  const signal = AbortSignal.any([userSignal, AbortSignal.timeout(240_000)]);
  const started = performance.now();
  onProgress?.(0, '正在加载 FFmpeg 引擎');
  const urls = await resolveDefaultCoreUrls();
  const canvas = document.createElement('canvas');
  canvas.width = 9;
  canvas.height = 8;
  const retained: Candidate[] = [];
  let candidates = 0;
  let similarRemoved = 0;
  let limited = false;
  let fallbackSegments = 0;
  let samplingProgress = 0;

  // Each window releases its WASM heap before the next decode. WORKERFS reuses the browser File handle.
  async function withVideo<T>(fn: (engine: FFmpeg, input: string, commandSignal: AbortSignal) => Promise<T>, timeout = 12_000) {
    const commandSignal = AbortSignal.any([signal, AbortSignal.timeout(timeout)]);
    const runtime = createSharedFFmpegRuntime({ resolveCoreUrls: async () => urls });
    const engine = await runtime.getFFmpeg({ signal: commandSignal });
    const cancel = watchAbort(commandSignal, () => engine.terminate());
    try {
      commandSignal.throwIfAborted();
      const input = await mountWorkerFile(engine, file, '/source');
      return await fn(engine, input, commandSignal);
    } finally {
      cancel();
      engine.terminate();
      runtime.reset();
    }
  }

  async function sample(start: number, end: number, tailOnly = false) {
    try {
      return await withVideo(async (engine, input, commandSignal) => {
        const folder = '/samples';
        await engine.createDir(folder, { signal: commandSignal });
        return collectSegment(engine, input, folder, start, end, limits, canvas, commandSignal, tailOnly);
      });
    } catch {
      signal.throwIfAborted();
      onProgress?.(samplingProgress, '部分范围切换为浏览器定时采样');
      try {
        const frames = await sampleBrowserSegment(file, start, end, limits, canvas, signal, tailOnly);
        fallbackSegments++;
        return frames;
      } catch {
        signal.throwIfAborted();
        throw new Error('浏览器无法在 ' + seconds(start) + '–' + seconds(end) + ' 秒抽取可靠关键帧，请缩短范围或更换支持此视频格式的浏览器。');
      }
    }
  }

  try {
    const { sourceDurationMs, hasAudio } = await withVideo(async (engine, input, commandSignal) => {
      let sourceDurationMs = 0;
      let hasAudio = false;
      let inputHeader = true;
      const onProbe = ({ message }: { message: string }) => {
        if (message.includes('Stream mapping:')) inputHeader = false;
        if (!inputHeader) return;
        const duration = message.match(/Duration:\s+(\d+):(\d+):([\d.]+)/);
        if (duration) sourceDurationMs = Math.round((Number(duration[1]) * 3600 + Number(duration[2]) * 60 + Number(duration[3])) * 1000);
        if (/Stream #\d+:\d+.*Audio:/.test(message)) hasAudio = true;
      };
      engine.on('log', onProbe);
      try {
        const status = await engine.exec(['-hide_banner', '-i', input, '-map', '0:v:0', '-t', '0.01', '-f', 'null', '-'], 10_000, { signal: commandSignal });
        if (status !== 0) throw new Error('无法读取源视频信息或视频轨道。');
      } finally {
        engine.off('log', onProbe);
      }
      return { sourceDurationMs, hasAudio };
    });
    if (!Number.isSafeInteger(sourceDurationMs) || sourceDurationMs <= 0) throw new Error('无法确认源视频时长。');
    const { startMs } = range;
    const endMs = range.endMs ?? sourceDurationMs;
    if (!(0 <= startMs && startMs < endMs && endMs <= sourceDurationMs)) {
      throw new Error('请选择视频有效时长内的分析范围。');
    }

    const length = endMs - startMs;
    const segmentCount = Math.ceil(length / segmentDuration);
    if (segmentCount > Math.floor(limits.max_frames / 2)) throw new Error('所选范围过长，请缩短分析范围后重试。');
    const samplingStart = performance.now();
    const interval = limits.interval_seconds * 1000;
    for (let index = 0; index < segmentCount; index++) {
      const segmentStart = startMs + Math.floor(index * length / segmentCount);
      const segmentEnd = startMs + Math.floor((index + 1) * length / segmentCount);
      samplingProgress = 5 + Math.round(66 * index / segmentCount);
      onProgress?.(samplingProgress, '正在采样关键帧 ' + (index + 1) + ' / ' + segmentCount);
      const samples = await sample(segmentStart, segmentEnd);
      if (index === segmentCount - 1 && segmentEnd - segmentStart > tailDuration) {
        const tail = await sample(segmentEnd - tailDuration, segmentEnd, true);
        if (tail[0] && !samples.some(frame => frame.timestamp_ms === tail[0].timestamp_ms)) samples.push(tail[0]);
      }
      samples.sort((a, b) => a.timestamp_ms - b.timestamp_ms);
      candidates += samples.length;
      const unique: Candidate[] = [];
      for (const frame of samples) {
        const last = unique.at(-1);
        if (last && frame.sample_reason !== 'tail' && frame.timestamp_ms - last.timestamp_ms < interval - 1 &&
            sampleDistances(last.dhash, frame.dhash) <= limits.dhash_distance) {
          similarRemoved++;
          continue;
        }
        unique.push(frame);
      }
      const valid = unique.filter(frame => frame.blob.size <= limits.frame_bytes);
      const quota = Math.floor((index + 1) * limits.max_frames / segmentCount) -
        Math.floor(index * limits.max_frames / segmentCount);
      const balanced = spreadFrames(valid, quota, Math.floor(limits.upload_bytes / segmentCount));
      if (balanced.length < unique.length) limited = true;
      retained.push(...balanced);
    }
    if (!retained.length) throw new Error('未保留有效关键帧，请缩短范围或调整上传限制。');
    if (retained[0].timestamp_ms > startMs + interval || retained.at(-1)!.timestamp_ms < endMs - interval) limited = true;
    const samplingMs = performance.now() - samplingStart;
    let audio: { blob: Blob; filename: string } | undefined;
    let audioMs = 0;
    if (mode === 'multimodal' && hasAudio) {
      const audioStart = performance.now();
      onProgress?.(77, '正在提取所选范围的 MP3');
      audio = await withVideo(async (engine, input, commandSignal) => {
        const status = await engine.exec([
          '-ss', seconds(startMs), '-t', seconds(length), '-i', input, '-map', '0:a:0', '-vn',
          '-af', 'aresample=async=1:first_pts=0', '-c:a', 'libmp3lame', '-ar', '16000', '-ac', '1', '-b:a', '64k', '/range.mp3',
        ], 60_000, { signal: commandSignal });
        if (status !== 0) throw new Error('音轨存在，但 MP3 提取失败。');
        const bytes = await engine.readFile('/range.mp3', 'binary', { signal: commandSignal });
        if (typeof bytes === 'string' || !bytes.length) throw new Error('MP3 提取结果为空。');
        return {
          blob: new Blob([new Uint8Array(bytes).buffer], { type: 'audio/mpeg' }),
          filename: file.name.replace(/\.[^/.]+$/, '').slice(0, 248) + '.mp3',
        };
      }, 60_000);
      audioMs = performance.now() - audioStart;
    }
    onProgress?.(90, '正在生成关键帧校验清单');
    const frames: PreparedFrame[] = [];
    for (const [index, frame] of retained.entries()) {
      signal.throwIfAborted();
      const digest = await crypto.subtle.digest('SHA-256', await frame.blob.arrayBuffer());
      frames.push({
        ...frame, frame_key: 'frame-' + (index + 1), size_bytes: frame.blob.size,
        digest: Array.from(new Uint8Array(digest), byte => byte.toString(16).padStart(2, '0')).join(''),
        coverage_end_ms: Math.min(retained[index + 1]?.timestamp_ms ?? endMs, frame.timestamp_ms + interval),
      });
    }
    onProgress?.(100, '本地预处理完成');
    return {
      frames, audio, audioState: audio ? 'uploaded' as const : mode === 'multimodal' ? 'no_audio_track' as const : 'not_requested' as const,
      sourceDurationMs, startMs, endMs, candidates, limited, similarRemoved, fallbackSegments,
      metrics: { samplingMs, audioMs, preprocessMs: performance.now() - started },
    };
  } finally {
    URL.revokeObjectURL(urls.coreURL);
    URL.revokeObjectURL(urls.wasmURL);
    canvas.width = 0;
    canvas.height = 0;
  }
}
