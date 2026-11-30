import { FFmpeg } from '@ffmpeg/ffmpeg';
import { zipSync } from 'fflate';

import {
  buildLocalClipSpecs,
  buildClipArchiveName,
  type LocalClipExportFailure,
} from '../utils/localClipExport';
import {
  cleanupFfmpegPaths,
  createAbortError,
  createSharedFFmpegRuntime,
  ensureDir,
  mountWorkerFile,
  throwIfAborted,
  watchAbort,
} from './ffmpegRuntime';

export interface LocalClipExportProgress {
  stage: 'loading' | 'reading' | 'clipping' | 'zipping' | 'done';
  currentClip: number;
  totalClips: number;
  message: string;
}

interface ExportVideoClipsLocallyOptions {
  videoFile: File;
  clips: Array<{
    clip_index: number;
    title: string;
    start_time: number;
    end_time: number;
  }>;
  videoStartOffset?: number;
  archiveName: string;
  expectedDuration?: number | null;
  onProgress?: (progress: LocalClipExportProgress) => void;
  signal?: AbortSignal;
  includeClipFiles?: boolean;
}

interface LocalClipExportResult {
  blob: Blob | null;
  filename: string;
  succeeded: number;
  failed: LocalClipExportFailure[];
  files: { clipIndex: number; filename: string; blob: Blob }[];
}

const clipExporterRuntime = createSharedFFmpegRuntime<FFmpeg>();

export async function exportVideoClipsLocally({
  videoFile,
  clips,
  videoStartOffset = 0,
  archiveName,
  expectedDuration,
  onProgress,
  signal,
  includeClipFiles = false,
}: ExportVideoClipsLocallyOptions): Promise<LocalClipExportResult> {
  const ffmpeg = await clipExporterRuntime.getFFmpeg({
    onLoadProgress: (message) => {
      onProgress?.({
        stage: 'loading',
        currentClip: 0,
        totalClips: 0,
        message,
      });
    },
    loadingMessage: '正在加载本地切片引擎',
    readyMessage: null,
    signal,
  });
  const clipSpecs = buildLocalClipSpecs(clips, videoStartOffset);
  const failed: LocalClipExportFailure[] = [];
  const archiveEntries: Record<string, Uint8Array> = {};
  const files: LocalClipExportResult['files'] = [];
  const inputDir = '/input';
  const outputDir = '/output';
  let aborted = false;

  const stopWatchingAbort = watchAbort(signal, () => {
    aborted = true;
    ffmpeg.terminate();
    clipExporterRuntime.reset();
  });

  try {
    throwIfAborted(signal);

    onProgress?.({
      stage: 'reading',
      currentClip: 0,
      totalClips: clipSpecs.length,
      message: '正在读取视频文件',
    });

    await ensureDir(ffmpeg, inputDir);
    await ensureDir(ffmpeg, outputDir);
    const inputPath = await mountWorkerFile(ffmpeg, videoFile, inputDir);

    if (expectedDuration) {
      let actualDuration: number | undefined;
      const onLog = ({ message }: { message: string }) => {
        const time = message.match(/Duration:\s+(\d+):(\d+):([\d.]+)/);
        if (time) actualDuration = Number(time[1]) * 3600 + Number(time[2]) * 60 + Number(time[3]);
      };
      ffmpeg.on('log', onLog);
      try {
        await ffmpeg.exec(['-i', inputPath, '-t', '0.01', '-f', 'null', '-'], -1, { signal });
      } finally {
        ffmpeg.off('log', onLog);
      }
      if (actualDuration !== undefined && Math.abs(actualDuration - expectedDuration) > 2) {
        throw new Error('所选视频时长与原任务不一致，请重新选择原视频');
      }
    }

    for (const [index, clip] of clipSpecs.entries()) {
      throwIfAborted(signal);

      onProgress?.({
        stage: 'clipping',
        currentClip: index + 1,
        totalClips: clipSpecs.length,
        message: `正在切片 ${index + 1} / ${clipSpecs.length}`,
      });

      const outputPath = `${outputDir}/${clip.outputName}`;

      try {
        const exitCode = await ffmpeg.exec(
          [
            '-ss',
            clip.startTime.toFixed(3),
            '-i',
            inputPath,
            '-t',
            clip.duration.toFixed(3),
            '-c:v', 'libx264',
            '-preset', 'ultrafast',
            '-pix_fmt', 'yuv420p',
            '-c:a', 'aac',
            '-movflags', '+faststart',
            '-y',
            outputPath,
          ],
          -1,
          { signal },
        );

        if (exitCode !== 0) {
          throw new Error(`ffmpeg exit code ${exitCode}`);
        }

        const fileData = await ffmpeg.readFile(outputPath, 'binary', { signal });
        if (typeof fileData === 'string' || fileData.length === 0) {
          throw new Error('导出结果为空');
        }
        const bytes = new Uint8Array(fileData);
        if (includeClipFiles) {
          files.push({ clipIndex: clip.clipIndex, filename: clip.outputName,
            blob: new Blob([bytes.buffer], { type: 'video/mp4' }) });
        } else {
          archiveEntries[clip.outputName] = bytes;
        }
        await ffmpeg.deleteFile(outputPath);
      } catch (error) {
        if (signal?.aborted) {
          throw createAbortError();
        }

        failed.push({
          clipIndex: clip.clipIndex,
          title: clip.title,
          reason: error instanceof Error ? error.message : String(error),
        });
      }
    }

    const succeeded = includeClipFiles ? files.length : Object.keys(archiveEntries).length;
    if (succeeded === 0) {
      throw new Error('所有片段导出失败，未生成可下载文件');
    }

    const singleFile = clipSpecs.length === 1;
    if (!includeClipFiles && !singleFile) {
      onProgress?.({
        stage: 'zipping',
        currentClip: clipSpecs.length,
        totalClips: clipSpecs.length,
        message: '正在打包 ZIP',
      });
    }

    const filename = singleFile ? clipSpecs[0].outputName : buildClipArchiveName(archiveName);
    const bytes = includeClipFiles ? null : new Uint8Array(singleFile ? archiveEntries[filename] : zipSync(archiveEntries));
    const result = {
      blob: bytes ? new Blob([bytes.buffer], { type: singleFile ? 'video/mp4' : 'application/zip' }) : null,
      filename, succeeded, failed, files,
    };

    onProgress?.({
      stage: 'done',
      currentClip: clipSpecs.length,
      totalClips: clipSpecs.length,
      message: includeClipFiles ? '准备上传成品' : '准备下载',
    });

    return result;
  } catch (error) {
    if (aborted || signal?.aborted) {
      throw createAbortError();
    }
    throw error;
  } finally {
    stopWatchingAbort();

    await cleanupFfmpegPaths(ffmpeg, {
      mounts: [inputDir],
      directories: [outputDir, inputDir],
    });

    if (aborted || signal?.aborted) {
      clipExporterRuntime.reset();
    }
  }
}
