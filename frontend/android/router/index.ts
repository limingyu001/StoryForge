import { createRouter, createWebHashHistory } from 'vue-router'

import AndroidShell from '../App.vue'

const router = createRouter({
  // Hash history keeps every deep link on /index.html; only the local API host changes per launch.
  history: createWebHashHistory(),
  routes: [
    {
      path: '/',
      component: AndroidShell,
      children: [
        {
          path: '',
          name: 'home',
          component: () => import('@/views/HomeView.vue'),
          meta: { title: '故事墙' },
        },
        {
          path: 'projects',
          name: 'projects',
          component: () => import('@/views/ProjectsView.vue'),
          meta: { title: '我的项目' },
        },
        {
          path: 'projects/:projectId',
          name: 'project-detail',
          component: () => import('../views/AndroidProjectView.vue'),
          meta: { title: '项目素材' },
        },
        {
          path: 'projects/:projectId/analysis',
          name: 'project-analysis',
          component: () => import('../views/AndroidAnalysisView.vue'),
          meta: { title: '素材分析' },
        },
        {
          path: 'projects/:projectId/editor',
          name: 'project-editor',
          component: () => import('../views/AndroidEditorView.vue'),
          meta: { title: '剪辑工作台' },
        },
        {
          path: 'settings',
          name: 'settings',
          component: () => import('../views/AndroidSettingsView.vue'),
          meta: { title: '设置' },
        },
      ],
    },
    { path: '/:pathMatch(.*)*', redirect: '/' },
  ],
})

router.afterEach((to) => {
  const title = typeof to.meta.title === 'string' ? to.meta.title : ''
  document.title = (title ? title + ' · ' : '') + 'StoryForge 轻剪'
})

export default router
