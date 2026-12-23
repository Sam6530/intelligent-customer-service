import { z } from 'zod'
import { decode, json } from './http'
import { userSchema, knowledgeSchema, conversationSchema, turn, publicSummary, adminSummary, adminDetail, conversationRow, feedbackSchema, ticketRow, draftSchema, ticketSchema, pageSchema, okSchema, type Role } from './schema'

const id = encodeURIComponent
const page = (n: number, q = '') => `page=${n}&page_size=8&q=${encodeURIComponent(q)}`
export const api = {
  me: () => decode(userSchema, '/auth/me'),
  login: (username: string, password: string) => decode(userSchema, '/auth/login', json('POST', { username, password })),
  register: (username: string, password: string, display_name: string, student_number:string) => decode(okSchema, '/auth/register', json('POST', { username, password, display_name, student_number })),
  logout: () => decode(okSchema, '/auth/logout', json('POST')),
  knowledge: (n = 1, q = '') => decode(pageSchema(publicSummary), '/knowledge?' + page(n,q)),
  adminList: (n:number,q:string) => decode(pageSchema(adminSummary), '/admin/knowledge?' + page(n,q)),
  adminDetail: (key:string) => decode(adminDetail, '/admin/knowledge/' + id(key)),
  knowledgeDetail: (key: string) => decode(knowledgeSchema, `/knowledge/${id(key)}`),
  previewUrl: (url:string) => decode(z.object({title:z.string(),content:z.string(),source_name:z.string(),source_url:z.string()}), '/admin/knowledge/preview-url', json('POST',{url})),
  saveKnowledge: (key: string | null, data: unknown) => decode(adminDetail, `/admin/knowledge${key ? '/' + id(key) : ''}`, json(key ? 'PATCH' : 'POST', data)),
  knowledgeAction: (key: string, action: 'publish' | 'disable') => decode(adminDetail, `/admin/knowledge/${id(key)}/${action}`, json('POST')),
  upload: (file: File, fields: Record<string,string>) => { const form = new FormData(); for (const [key,value] of Object.entries(fields)) if(value) form.append(key,value); form.append('file', file); return decode(adminDetail, '/admin/knowledge/upload', { method: 'POST', body: form }) },
  conversations: (n = 1) => decode(pageSchema(conversationRow), `/conversations?${page(n)}`),
  conversation: (key: string) => decode(conversationSchema, `/conversations/${id(key)}`),
  createConversation: () => decode(conversationRow, '/conversations', json('POST', {})),
  ask: (key: string, question: string, request_id: string) => decode(turn, `/conversations/${id(key)}/messages`, json('POST', { question, request_id })),
  feedback: (key: string, helpful: boolean, comment: string) => decode(feedbackSchema, `/answers/${id(key)}/feedback`, json('POST', { rating: helpful ? 'HELPFUL' : 'UNHELPFUL', comment })),
  tickets: (n = 1, staff = false, query = '') => decode(pageSchema(ticketRow), `${staff ? '/staff' : ''}/tickets?${page(n)}&${query}`),
  ticket: (key: string, staff = false) => decode(ticketSchema, `${staff ? '/staff' : ''}/tickets/${id(key)}`),
  draft: (data:unknown) => decode(draftSchema, '/tickets/draft-summary', json('POST',data)),
  createTicket: (data: unknown) => decode(ticketSchema, '/tickets', json('POST', data)),
  ticketAction: (key: string, action: 'assign' | 'reply' | 'close', data: unknown = {}) => decode(ticketSchema, `/staff/tickets/${id(key)}/${action}`, json('POST', data)),
  users: (n = 1) => decode(pageSchema(userSchema), `/admin/users?${page(n)}`),
  roles: (key: string, roles: Role[], handling:string[], dispatch:string[]) => decode(z.undefined(), `/admin/users/${id(key)}/roles`, json('PUT', { roles, handling, dispatch })),
}
export const labels: Record<string, string> = { STUDENT:'学生可见', STAFF:'工作人员可见', ADMIN:'管理员可见', student: '学生', staff: '工作人员', admin: '管理员', ANSWERED: '有据可查', NEED_CLARIFICATION: '请补充信息', NO_EVIDENCE: '依据不足', UNAVAILABLE: '服务暂不可用', DRAFT: '草稿', PUBLISHED: '已发布', DISABLED: '已停用', PENDING: '等待处理', PROCESSING: '处理中', READY: '索引就绪', FAILED: '处理失败', OPEN: '待处理', ASSIGNED: '已分派', REPLIED: '已回复', CLOSED: '已关闭', PUBLIC: '公开', AUTHENTICATED: '登录可见' }
export const timeText = (value: string) => new Date(value).toLocaleString('zh-CN', { hour12: false })
