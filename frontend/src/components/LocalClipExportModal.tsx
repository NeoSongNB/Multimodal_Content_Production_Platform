import { useMemo, useRef, useState } from 'react';

import StudioDialog from './StudioDialog';
import { formatFileSize } from '../services/audioExtractor';
import type { LocalClipExportProgress } from '../services/videoClipExporter';
import { evaluateVideoSelection } from '../utils/videoFileMatch';

interface LocalClipExportModalProps {
  open: boolean;
  taskFilename: string;
  clipCount: number;
  exporting: boolean;
  exportMessage: string;
  progress: LocalClipExportProgress | null;
  onClose: () => void;
  onConfirm: (file: File, downloadCopy: boolean, archive: boolean) => Promise<void>;
  onCancelExport: () => void;
}

export default function LocalClipExportModal({
  open,
  taskFilename,
  clipCount,
  exporting,
  exportMessage,
  progress,
  onClose,
  onConfirm,
  onCancelExport,
}: LocalClipExportModalProps) {
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [isDragging, setIsDragging] = useState(false);
  const [downloadCopy, setDownloadCopy] = useState(false);
  const [archive, setArchive] = useState(true);
  const fileInputRef = useRef<HTMLInputElement>(null);

  const selectionResult = useMemo(() => {
    if (!selectedFile) return null;
    return evaluateVideoSelection({
      taskFilename,
      fileName: selectedFile.name,
      mimeType: selectedFile.type,
      sizeBytes: selectedFile.size,
    });
  }, [selectedFile, taskFilename]);

  const handleSelect = (file: File | null) => {
    if (!file || exporting) return;
    setSelectedFile(file);
  };

  const handleDrop = (event: React.DragEvent<HTMLDivElement>) => {
    event.preventDefault();
    setIsDragging(false);
    handleSelect(event.dataTransfer.files?.[0] ?? null);
  };

  const canStart = !!selectedFile && selectionResult?.isVideoLike && (archive || downloadCopy);

  return (
    <StudioDialog open={open} wide locked={exporting} onClose={onClose}
      labelledBy="clip-export-heading" describedBy="clip-export-description">
      <div className="p-5 sm:p-6">
        <h3 id="clip-export-heading" className="text-lg font-bold mb-1">裁切所选片段</h3>
        <p id="clip-export-description" className="text-sm text-slate-600 mb-4">
          选择本任务的原视频。在浏览器裁切 {clipCount} 段后，可下载、归档或同时执行。
        </p>

        <div
          className={`upload-zone !block !min-h-0 rounded-2xl border-2 border-dashed p-5 mb-4 cursor-pointer ${
            isDragging
              ? 'border-violet-500 bg-violet-500/10'
              : 'border-slate-300 bg-white hover:border-slate-500'
          } ${exporting ? 'pointer-events-none opacity-70' : ''}`}
          onClick={() => fileInputRef.current?.click()}
          onDragOver={(event) => {
            event.preventDefault();
            if (!exporting) setIsDragging(true);
          }}
          onDragLeave={(event) => {
            event.preventDefault();
            setIsDragging(false);
          }}
          onDrop={handleDrop}
        >
          <input
            ref={fileInputRef}
            type="file"
            accept="video/*,.mkv,.flv,.avi,.wmv,.ts,.m4v"
            className="hidden"
            disabled={exporting}
            onChange={(event) => handleSelect(event.target.files?.[0] ?? null)}
          />

          {selectedFile ? (
            <div className="space-y-2">
              <div className="flex items-start justify-between gap-3">
                <div className="min-w-0">
                  <p className="text-sm font-medium text-slate-900 break-all">{selectedFile.name}</p>
                  <p className="text-xs text-slate-600 mt-1">
                    {formatFileSize(selectedFile.size)}
                    {selectionResult?.isLikelyMatch ? ' · 与当前任务匹配' : ''}
                  </p>
                </div>
                {!exporting && (
                  <button
                    type="button"
                    className="shrink-0 px-3 py-1.5 text-xs rounded-lg bg-slate-200 hover:bg-slate-300 text-slate-800 transition-colors"
                    onClick={(event) => {
                      event.stopPropagation();
                      fileInputRef.current?.click();
                    }}
                  >
                    重新选择
                  </button>
                )}
              </div>

              {selectionResult?.warning && (
                <p className="text-xs text-amber-800 bg-amber-500/10 border border-amber-500/20 rounded-lg px-3 py-2">
                  {selectionResult.warning}
                </p>
              )}
            </div>
          ) : (
            <div className="text-center py-3">
              <div className="w-14 h-14 mx-auto mb-3 rounded-2xl bg-violet-500/10 border border-violet-500/20 flex items-center justify-center">
                <svg className="w-7 h-7 text-indigo-700" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.8} d="M7 16a4 4 0 01-.88-7.903A5 5 0 1115.9 6L16 6a5 5 0 011 9.9M15 13l-3-3m0 0l-3 3m3-3v12" />
                </svg>
              </div>
              <button type="button" autoFocus className="btn-secondary" onClick={event => {
                event.stopPropagation();
                fileInputRef.current?.click();
              }}>选择原视频</button>
              <p className="text-xs text-slate-600 mt-2">
                建议选择与任务文件名相同的原视频：<span className="text-indigo-700 break-all">{taskFilename}</span>
              </p>
            </div>
          )}
        </div>

        <label className="flex items-center gap-2 mb-2 text-sm text-slate-700">
          <input type="checkbox" checked={archive} disabled={exporting} onChange={event => setArchive(event.target.checked)} />
          保存到素材中心
        </label>
        <label className="flex items-center gap-2 mb-4 text-sm text-slate-700">
          <input type="checkbox" checked={downloadCopy} disabled={exporting}
            onChange={event => setDownloadCopy(event.target.checked)} />
          下载到本机
        </label>

        {progress && (
          <div role="status" className="mb-4 rounded-xl bg-slate-50 border border-slate-200 px-4 py-3">
            <p className="text-sm text-indigo-700">{progress.message}</p>
            <p className="text-xs text-slate-600 mt-1">
              {progress.stage === 'clipping'
                ? `阶段：本地切片 · ${progress.currentClip}/${progress.totalClips}`
                : progress.stage === 'done'
                  ? '阶段：成品已就绪'
                  : progress.stage === 'reading'
                    ? '阶段：读取视频'
                    : '阶段：加载引擎'}
            </p>
          </div>
        )}

        {exportMessage && (
          <p role="status" className="text-xs text-slate-700 bg-white border border-slate-200 rounded-lg px-3 py-2 mb-4">
            {exportMessage}
          </p>
        )}

        <div className="flex gap-3 justify-end">
          {exporting ? (
            <button
              type="button"
              onClick={onCancelExport}
              className="btn-secondary"
            >
              取消切片
            </button>
          ) : (
            <button
              type="button"
              onClick={onClose}
              className="btn-secondary"
            >
              关闭
            </button>
          )}

          <button
            type="button"
            disabled={!canStart || exporting}
            onClick={async () => {
              if (!selectedFile) return;
              await onConfirm(selectedFile, downloadCopy, archive);
            }}
            className="btn-primary"
          >
            {exporting ? '切片中...' : '开始裁切'}
          </button>
        </div>
      </div>
    </StudioDialog>
  );
}
