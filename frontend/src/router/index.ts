import { createRouter, createWebHistory } from 'vue-router'

import MainLayout from '@/layouts/MainLayout.vue'
import { recordNavigation } from '@/router/pageTransitions'

const router = createRouter({
  history: createWebHistory(import.meta.env.BASE_URL),
  scrollBehavior: (_to, _from, savedPosition) => savedPosition ?? { top: 0 },
  routes: [
    {
      path: '/',
      component: MainLayout,
      children: [
        {
          path: '',
          name: 'home',
          component: () => import('@/views/HomeView.vue'),
          meta: { title: '主页', sidebar: true , tab: true },
        },
        {
          path: 'projects',
          name: 'projects',
          component: () => import('@/views/ProjectsView.vue'),
          meta: { title: '我的项目', sidebar: true , tab: true },
        },
        {
          path: 'library',
          name: 'library',
          component: () => import('@/views/AssetLibraryView.vue'),
          meta: { title: '素材库', sidebar: true , tab: true },
        },
        {
          path: 'projects/:projectId',
          name: 'project-detail',
          component: () => import('@/views/ProjectDetailView.vue'),
          meta: { title: '项目详情' },
        },
        {
          path: 'settings',
          name: 'settings',
          component: () => import('@/views/SettingsView.vue'),
          meta: { title: '设置', sidebar: true , tab: true },
        },
        {
          path: 'projects/:projectId/editor',
          name: 'project-editor',
          component: () => import('@/views/EditorView.vue'),
          meta: { title: '剪辑工作台', fullWidth: true },
        },
        {
          path: ':pathMatch(.*)*',
          name: 'not-found',
          component: () => import('@/views/NotFoundView.vue'),
          meta: { title: '页面不存在' },
        },
      ],
    },
  ],
})

router.afterEach((to, from) => {
  const title = typeof to.meta.title === 'string' ? to.meta.title : ''
  document.title = title ? `${title} · StoryForge` : 'StoryForge · AI 智能剪辑工作台'

  // 手机端原生风格转场：按历史栈位置 + 路由层级决定 push / pop / fade
  recordNavigation(to, from)
})

export default router