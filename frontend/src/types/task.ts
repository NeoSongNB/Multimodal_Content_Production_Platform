export interface TaskClip {
  id: string;
  clip_index: number;
  title: string;
  summary: string;
  clip_type: string;
  start_time: number;
  end_time: number;
  duration: number;
  virality_score: number;
  tags?: string[];
  is_selected?: boolean;
  is_supplemental?: boolean;
  evidence_ids?: string[];
  modalities?: ('asr' | 'ocr' | 'vlm')[];
  recommendation_reason?: string | null;
  oss_key?: string | null;
  download_url?: string | null;
}

export interface TaskListItem {
  id: string;
  status: string;
  video_filename: string;
  video_duration?: number | null;
  progress: number;
  progress_message: string;
  created_at: string;
}

export interface TaskDetail extends TaskListItem {
  video_oss_key: string;
  video_start_offset: number;
  error_message: string | null;
  updated_at: string;
  clips: TaskClip[];
  skipped_supplemental_count?: number;
  analysis_mode?: 'multimodal' | 'audio_only' | 'visual_only';
  branch_status?: BranchStatus;
  coverage?: {
    source_duration_ms: number;
    range_start_ms: number;
    range_end_ms: number;
    retained_frames: number;
    candidate_frames?: number | null;
    limited?: boolean;
    missing?: { stage: 'ocr' | 'vlm'; start_ms: number; end_ms: number }[];
  } | null;
  warnings?: string[];
  degraded?: boolean;
}

export type BranchStatus = Partial<Record<'asr' | 'visual', { status: string; reason?: string | null }>>;

export interface VideoEvidence {
  id: string;
  modality: 'asr' | 'ocr' | 'vlm';
  start_ms: number;
  end_ms: number;
  frame_id?: string;
  text?: string;
  description?: string;
  certainty?: 'observed' | 'inferred' | 'unknown';
}
export interface VideoContextPage {
  page: number;
  page_size: number;
  total: number;
  items: { start_ms: number; end_ms: number; transcript: VideoEvidence[]; visual_evidence: VideoEvidence[] }[];
}
