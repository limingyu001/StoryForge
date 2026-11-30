export type ProjectStatus =
  | 'created'
  | 'uploaded'
  | 'analyzing'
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

export interface Project {
  id: string
  name: string
  status: ProjectStatus
  created_at: string
  updated_at: string
  media_files: MediaFile[]
}

export interface ProjectCreatePayload {
  name: string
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
    hint: '项目已创建，等待原始素材',
  },
  uploaded: {
    label: '素材就绪',
    tone: 'ready',
    hint: '原始素材已入库，等待 Agent 分析',
  },
  analyzing: {
    label: '分析中',
    tone: 'active',
    hint: '导演 Agent 正在理解素材',
  },
  editing: {
    label: '剪辑中',
    tone: 'active',
    hint: '剪辑 Agent 正在编排时间线',
  },
  rendering: {
    label: '渲染中',
    tone: 'active',
    hint: '执行器正在生成成片',
  },
  completed: {
    label: '已完成',
    tone: 'done',
    hint: '成片渲染完成',
  },
  failed: {
    label: '处理失败',
    tone: 'error',
    hint: '处理流程遇到错误',
  },
}

export interface HealthResponse {
  status: 'ok' | 'degraded'
  service: string
  version: string
  database: 'ok' | 'error'
  storage: 'ok' | 'error'
}