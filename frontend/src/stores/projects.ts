import { defineStore } from 'pinia'
import { computed, ref } from 'vue'

import { extractErrorMessage } from '@/api/client'
import {
  createProject as createProjectRequest,
  getProject,
  getProjects,
  uploadVideo as uploadVideoRequest,
} from '@/api/projects'
import type { MediaFile, Project } from '@/types/project'

export interface CreateProjectResult {
  project: Project
  uploadError: string | null
}

export const useProjectStore = defineStore('projects', () => {
  const projects = ref<Project[]>([])
  const currentProject = ref<Project | null>(null)
  const loadingProjects = ref(false)
  const loadingProject = ref(false)
  const creating = ref(false)
  const uploading = ref(false)
  const uploadProgress = ref(0)
  const listError = ref('')
  const detailError = ref('')
  let detailRequestSequence = 0

  const hasProjects = computed(() => projects.value.length > 0)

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

  async function createProject(name: string, file?: File | null): Promise<CreateProjectResult> {
    creating.value = true
    uploadProgress.value = 0

    try {
      const project = await createProjectRequest({ name })
      let uploadError: string | null = null

      if (file) {
        uploading.value = true
        try {
          await uploadVideoRequest(project.id, file, (percent) => {
            uploadProgress.value = percent
          })
        } catch (error) {
          uploadError = extractErrorMessage(error)
        } finally {
          uploading.value = false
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

  async function uploadVideo(projectId: string, file: File): Promise<MediaFile> {
    uploading.value = true
    uploadProgress.value = 0

    try {
      const media = await uploadVideoRequest(projectId, file, (percent) => {
        uploadProgress.value = percent
      })
      const project = await getProject(projectId)
      currentProject.value = project
      upsertProject(project)
      return media
    } finally {
      uploading.value = false
    }
  }

  return {
    projects,
    currentProject,
    loadingProjects,
    loadingProject,
    creating,
    uploading,
    uploadProgress,
    listError,
    detailError,
    hasProjects,
    loadProjects,
    loadProject,
    createProject,
    uploadVideo,
  }
})