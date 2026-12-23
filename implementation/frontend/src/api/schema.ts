import { z } from 'zod'

export const roleSchema = z.enum(['student', 'staff', 'admin'])
export type Role = z.infer<typeof roleSchema>
export const userSchema = z.object({ id: z.string(), display_name: z.string(), roles: z.array(roleSchema), handling:z.array(z.string()).optional(), dispatch:z.array(z.string()).optional() })
export type User = z.infer<typeof userSchema>
export const categories = { ACADEMIC:'教务学籍', FINANCIAL_AID:'奖助勤贷', DORM_LOGISTICS:'宿管后勤', NETWORK_CARD:'校园卡与网络', FINANCE:'财务缴费', STUDENT_AFFAIRS:'学工与综合事务', GENERAL:'其他事务' }
const category = z.enum(Object.keys(categories) as [keyof typeof categories, ...(keyof typeof categories)[]])
const str = z.string(), version = z.number().int().positive()
const base = z.object({ id:str, title:str, category, summary:str.nullable(), source_name:str, source_url:str.nullable(),
  visibility_scope:z.enum(['PUBLIC','AUTHENTICATED','STUDENT','STAFF','ADMIN']), updated_at:str,
  index_status:z.enum(['PENDING','PROCESSING','READY','FAILED']) })
export const publicSummary = base.extend({version})
export const knowledgeSchema = publicSummary.extend({content:str})
export const adminSummary = base.extend({current_version:version, publish_status:z.enum(['DRAFT','PUBLISHED','DISABLED'])})
export const adminDetail = adminSummary.extend({content:str})
export type Knowledge = z.infer<typeof knowledgeSchema>
export type AdminRow = z.infer<typeof adminSummary>
export type PublicRow = z.infer<typeof publicSummary>
export const citationSchema = z.object({ knowledge_id:str, version, chunk_id:str, title:str, source:str, excerpt:str, source_current_status:str, source_current_status_label:str })
export const feedbackSchema = z.object({id:str,answer_id:str,rating:z.enum(['HELPFUL','UNHELPFUL']),is_updated:z.boolean()})
export const turn = z.object({question_id:str,answer_id:str,question:str,answer:str,request_id:str,
  status:z.enum(['ANSWERED','NEED_CLARIFICATION','NO_EVIDENCE']),citations:z.array(citationSchema),question_created_at:str,answer_created_at:str})
export const conversationRow = z.object({id:str,title:str,updated_at:str})
export const conversationSchema = conversationRow.extend({turns:z.array(turn)})
export type Conversation = z.infer<typeof conversationSchema>
export type Answer = z.infer<typeof turn>
export const draftSchema = z.object({suggested_title:str,suggested_question:str,suggested_category:category,
  context_preview:z.array(z.object({question:str,answer:str.nullish()}))})
export const ticketRow = z.object({id:str,title:str,confirmed_question:str,category,status:z.enum(['OPEN','ASSIGNED','REPLIED','CLOSED']),assignee_id:str.nullable(),assignee_display_name:str.nullable().optional(),uncovered:z.boolean().optional(),created_at:str})
export const ticketSchema = ticketRow.extend({
  resolution_note:str.nullable().optional(),
  context_snapshot:z.array(z.object({question:str,answer:str.nullable().optional()})).optional(),
  events:z.array(z.object({id:str,event_type:str,actor_display_name:str,created_at:str,
    previous_handler:str.nullable().optional(),next_handler:str.nullable().optional(),to_status:str})).optional(),
  description:str.nullable(),replies:z.array(z.object({id:str,content:str,author_display_name:str,created_at:str}))})
export type Ticket = z.infer<typeof ticketSchema>
export const pageSchema = <T extends z.ZodType>(item: T) => z.object({ items: z.array(item), total: z.number().int().nonnegative(), page: z.number().int().positive(), page_size: z.number().int().positive() })
export const okSchema = z.object({ ok: z.literal(true) })
