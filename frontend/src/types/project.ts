export type ProjectStatus =
  | 'created'
  | 'uploaded'
  | 'analyzing'
  | 'analyzed'
  | 'editing'
  | 'rendering'
  | 'completed'
  | 'failed'

export interface MediaFile {
  id: string
  file_name: string
  file_type: string
  file_size: number
  created_at: string
}

/** 浏览器预览代理状态。direct 表示直出原文件，ready 表示 H.264/AAC 代理已就绪。 */
export type MediaProxyStatusKind =
  | 'direct'
  | 'queued'
  | 'generating'
  | 'ready'
  | 'failed'

export interface MediaProxyStatus {
  media_id: string
  required: boolean
  status: MediaProxyStatusKind
  error: string | null
  revision: string | null
  progress: number | null
}

export interface ProjectProxyStatusResponse {
  project_id: string
  items: Record<string, MediaProxyStatus>
}

export type ProjectOrientation = 'landscape' | 'portrait' | 'square'

/** How the director authors a new cut. ``null`` lets it decide per turn. */
export type ProjectAgentMode = 'storyboard' | 'shot_list'

/** Lightweight analysis summary embedded in project responses for the story wall. */
export interface ProjectAnalysisBrief {
  title: string
  one_line_summary: string
  content_type: string
  keywords: string[]
  tone: string[]
  scene_count: number
  key_moment_count: number
  audio_event_count: number
  analyzed_media_count: number
}

export interface Project {
  id: string
  name: string
  status: ProjectStatus
  orientation: ProjectOrientation
  agent_mode: ProjectAgentMode | null
  created_at: string
  updated_at: string
  media_files: MediaFile[]
  analysis?: ProjectAnalysisBrief | null
}

export interface ProjectCreatePayload {
  name: string
  orientation: ProjectOrientation
  agent_mode?: ProjectAgentMode | null
}

export const AGENT_MODE_LABELS: Record<ProjectAgentMode, string> = {
  storyboard: 'Storyboard',
  shot_list: 'ShotsList',
}

export const ORIENTATION_LABELS: Record<ProjectOrientation, string> = {
  landscape: '横屏 16:9',
  portrait: '竖屏 9:16',
  square: '方形 1:1',
}

export const ORIENTATION_ASPECT: Record<
  ProjectOrientation,
  '16:9' | '9:16' | '1:1'
> = {
  landscape: '16:9',
  portrait: '9:16',
  square: '1:1',
}

export type StatusTone = 'neutral' | 'ready' | 'active' | 'done' | 'error'

export interface StatusMeta {
  label: string
  tone: StatusTone
  hint: string
}

export const STATUS_META: Record<ProjectStatus, StatusMeta> = {
  created: {
    label: '待上传',
    tone: 'neutral',
    hint: '项目建好了，放一段视频进来吧。',
  },
  uploaded: {
    label: '素材就绪',
    tone: 'ready',
    hint: '视频已经放好，可以开始分析了。',
  },
  analyzing: {
    label: '分析中',
    tone: 'active',
    hint: '正在看画面、听声音、读对白，稍等一下。',
  },
  analyzed: {
    label: '分析完成',
    tone: 'done',
    hint: '看完了，可以翻翻场景和摘要。',
  },
  editing: {
    label: '剪辑中',
    tone: 'active',
    hint: '正在把片段排成故事。',
  },
  rendering: {
    label: '渲染中',
    tone: 'active',
    hint: '正在生成最后的视频。',
  },
  completed: {
    label: '已完成',
    tone: 'done',
    hint: '剪好了，可以看看成片。',
  },
  failed: {
    label: '处理失败',
    tone: 'error',
    hint: '处理时出了点问题，可以再试一次。',
  },
}

export interface HealthResponse {
  status: 'ok' | 'degraded'
  service: string
  version: string
  database: 'ok' | 'error'
  storage: 'ok' | 'error'
  image_analysis_enabled?: boolean
}
