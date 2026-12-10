import { z } from 'zod'

export const roleSchema = z.enum(['student', 'staff', 'admin'])
export type Role = z.infer<typeof roleSchema>
export const userSchema = z.object({ id: z.string(), display_name: z.string(), roles: z.array(roleSchema) })
export type User = z.infer<typeof userSchema>
export const knowledgeSchema = z.object({
  id: z.string(), title: z.string(), content: z.string(), source: z.string(), version: z.string(),
  status: z.enum(['DRAFT', 'PUBLISHED', 'DISABLED']),
  index_status: z.enum(['PENDING', 'PROCESSING', 'READY', 'FAILED']),
  visibility: z.enum(['PUBLIC', 'AUTHENTICATED']), updated_at: z.string(),
})
export type Knowledge = z.infer<typeof knowledgeSchema>
export const citationSchema = z.object({ knowledge_id: z.string(), version: z.string(), chunk_id: z.string(), title: z.string(), source: z.string(), excerpt: z.string(), current_status: z.string().optional() })
export const answerSchema = z.object({ id: z.string(), status: z.enum(['ANSWERED', 'NEED_CLARIFICATION', 'NO_EVIDENCE', 'UNAVAILABLE']), answer: z.string(), citations: z.array(citationSchema), request_id: z.string() })
export type Answer = z.infer<typeof answerSchema>
export const messageSchema = z.object({ id: z.string(), question: z.string(), answer: answerSchema, created_at: z.string() })
export const conversationSchema = z.object({ id: z.string(), title: z.string(), updated_at: z.string(), messages: z.array(messageSchema) })
export type Conversation = z.infer<typeof conversationSchema>
export const ticketSchema = z.object({ id: z.string(), title: z.string(), description: z.string(), status: z.enum(['OPEN', 'ASSIGNED', 'REPLIED', 'CLOSED']), assignee_id: z.string().nullable(), created_at: z.string(), replies: z.array(z.object({ id: z.string(), content: z.string(), author_name: z.string(), created_at: z.string() })) })
export type Ticket = z.infer<typeof ticketSchema>
export const pageSchema = <T extends z.ZodType>(item: T) => z.object({ items: z.array(item), total: z.number().int().nonnegative(), page: z.number().int().positive(), page_size: z.number().int().positive() })
export const okSchema = z.object({ ok: z.literal(true) })
