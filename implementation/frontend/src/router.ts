import { createRouter, createWebHistory } from 'vue-router'
import { refreshSession, session, hasRole } from './session'
import { errorText } from './api/http'
import { ElMessage } from 'element-plus'

export const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', redirect: '/chat' },
    { path: '/login', component: () => import('./views/AuthView.vue') },
    { path: '/chat/:id?', component: () => import('./views/ChatView.vue') },
    { path: '/knowledge/:id?', component: () => import('./views/KnowledgeView.vue') },
    { path: '/history', component: () => import('./views/HistoryView.vue'), meta: { auth: true } },
    { path: '/tickets/:id?', component: () => import('./views/TicketsView.vue'), meta: { auth: true } },
    { path: '/staff/tickets/:id?', component: () => import('./views/TicketsView.vue'), meta: { auth: true, role: 'staff' } },
    { path: '/admin/knowledge', component: () => import('./views/AdminKnowledgeView.vue'), meta: { auth: true, role: 'admin' } },
    { path: '/admin/users', component: () => import('./views/UsersView.vue'), meta: { auth: true, role: 'admin' } },
    { path: '/:pathMatch(.*)*', component: () => import('./views/NotFoundView.vue') },
  ],
})
router.beforeEach(async to => {
  if (!session.initialized) {
    try { await refreshSession() } catch (error) { ElMessage.error(errorText(error)) }
  }
  if (to.meta.auth && !session.user) return { path: '/login', query: { redirect: to.fullPath } }
  if (to.meta.role && !hasRole(String(to.meta.role))) { ElMessage.error('你没有访问此页面的权限。'); return '/chat' }
})
export function safeRedirect(value: unknown) {
  return typeof value === 'string' && /^\/(?!\/)/.test(value) && !value.includes('\\') && !value.startsWith('/login') ? value : '/chat'
}
