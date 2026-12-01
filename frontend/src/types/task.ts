export interface SpecialEffect {
  time_point: string;
  effect: string;
  reason: string;
}

export interface EditingGuide {
  special_effects: SpecialEffect[];
  music: string;
  subtitles: string[];
  rhythm: string;
  cover: string;
}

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
  suggested_caption: string;
  tags?: string[];
  is_selected?: boolean;
  is_supplemental?: boolean;
  oss_key?: string | null;
  download_url?: string | null;
  viral_titles?: string[] | null;
  editing_guide?: EditingGuide | null;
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
}
