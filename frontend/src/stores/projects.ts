import { defineStore } from 'pinia'
import { computed, ref } from 'vue'

import { extractErrorMessage } from '@/api/client'
import {
  createProject as createProjectRequest,
  deleteProject as deleteProjectRequest,
  getProject,
  getProjects,
  uploadVideo as uploadVideoRequest,
} from '@/api/projects'
import type {
  MediaFile,
  Project,
  ProjectAgentMode,
  ProjectOrientation,
} from '@/types/project'

export interface CreateProjectResult {
  project: Project
  uploadError: string | null
}

export interface UploadFailure {
  fileName: string
  message: string
}

export interface UploadBatchResult {
  uploaded: MediaFile[]
  errors: UploadFailure[]
}

function normalizeFiles(input?: File[] | File | null): File[] {
  if (!input) return []
  return Array.isArray(input) ? input : [input]
}

export const useProjectStore = defineStore('projects', () => {
  const projects = ref<Project[]>([])
  const currentProject = ref<Project | null>(null)
  const loadingProjects = ref(false)
  const loadingProject = ref(false)
  const creating = ref(false)
  const uploading = ref(false)
  const uploadProgress = ref(0)
  const uploadQueueTotal = ref(0)
  const uploadQueueCompleted = ref(0)
  const uploadCurrentName = ref('')
  const uploadErrors = ref<UploadFailure[]>([])
  const listError = ref('')
  const detailError = ref('')
  let detailRequestSequence = 0

  const hasProjects = computed(() => projects.value.length > 0)

  async function deleteProject(projectId: string): Promise<void> {
    await deleteProjectRequest(projectId)
    projects.value = projects.value.filter((project) => project.id !== projectId)
    if (currentProject.value?.id === projectId) currentProject.value = null
  }

  function upsertProject(project: Project) {
    const index = projects.value.findIndex((item) => item.id === project.id)
    if (index >= 0) {
      projects.value[index] = project
    } else {
      projects.value.unshift(project)
    }
  }

  async function loadProjects(): Promise<void> {
    loadingProjects.value = true
    listError.value = ''
    try {
      projects.value = await getProjects()
    } catch (error) {
      listError.value = extractErrorMessage(error)
    } finally {
      loadingProjects.value = false
    }
  }

  async function loadProject(projectId: string): Promise<Project | null> {
    const requestId = ++detailRequestSequence
    loadingProject.value = true
    detailError.value = ''
    currentProject.value = null

    try {
      const project = await getProject(projectId)
      if (requestId !== detailRequestSequence) return null
      currentProject.value = project
      return project
    } catch (error) {
      if (requestId !== detailRequestSequence) return null
      detailError.value = extractErrorMessage(error)
      return null
    } finally {
      if (requestId === detailRequestSequence) {
        loadingProject.value = false
      }
    }
  }

  async function createProject(
    name: string,
    orientation: ProjectOrientation,
    filesInput?: File[] | File | null,
    agentMode?: ProjectAgentMode | null,
  ): Promise<CreateProjectResult> {
    const files = normalizeFiles(filesInput)
    creating.value = true
    uploadProgress.value = 0

    try {
      const project = await createProjectRequest({
        name,
        orientation,
        agent_mode: agentMode ?? null,
      })
      let uploadError: string | null = null

      if (files.length) {
        const result = await uploadVideos(project.id, files)
        if (result.errors.length) {
          uploadError = `${result.errors.length} 个文件没有传上去：${result.errors[0].message}`
        }
      }

      const hydrated = await getProject(project.id)
      upsertProject(hydrated)
      return { project: hydrated, uploadError }
    } finally {
      creating.value = false
      uploading.value = false
    }
  }

  async function uploadVideos(
    projectId: string,
    files: File[],
  ): Promise<UploadBatchResult> {
    const uploaded: MediaFile[] = []
    const errors: UploadFailure[] = []
    uploading.value = true
    uploadProgress.value = 0
    uploadQueueTotal.value = files.length
    uploadQueueCompleted.value = 0
    uploadCurrentName.value = ''
    uploadErrors.value = []

    try {
      for (let index = 0; index < files.length; index += 1) {
        const file = files[index]
        uploadCurrentName.value = file.name
        uploadQueueCompleted.value = index
        try {
          const media = await uploadVideoRequest(projectId, file, (percent) => {
            uploadProgress.value = Math.min(
              99,
              Math.round(((index + percent / 100) / files.length) * 100),
            )
          })
          uploaded.push(media)
        } catch (error) {
          errors.push({ fileName: file.name, message: extractErrorMessage(error) })
        }
        uploadQueueCompleted.value = index + 1
        uploadProgress.value = Math.round(((index + 1) / files.length) * 100)
      }

      if (uploaded.length) {
        const project = await getProject(projectId)
        currentProject.value = project
        upsertProject(project)
      }
      uploadErrors.value = errors
      return { uploaded, errors }
    } finally {
      uploading.value = false
      uploadCurrentName.value = ''
    }
  }

  async function uploadVideo(projectId: string, file: File): Promise<MediaFile> {
    const result = await uploadVideos(projectId, [file])
    if (result.errors.length) {
      throw new Error(result.errors[0].message)
    }
    if (!result.uploaded.length) {
      throw new Error('文件没有上传成功')
    }
    return result.uploaded[0]
  }

  return {
    projects,
    currentProject,
    loadingProjects,
    loadingProject,
    creating,
    uploading,
    uploadProgress,
    uploadQueueTotal,
    uploadQueueCompleted,
    uploadCurrentName,
    uploadErrors,
    listError,
    detailError,
    hasProjects,
    loadProjects,
    loadProject,
    createProject,
    deleteProject,
    uploadVideo,
    uploadVideos,
  }
})