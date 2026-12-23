import { expect, it, vi } from 'vitest'
import { ticketSchema } from '../src/api/schema'

vi.stubGlobal('window', new EventTarget())

it('管理员可直接进入工单工作台，学生不可进入', async () => {
  const {hasRole,setUser} = await import('../src/session')
  setUser({id:'a',display_name:'甲',roles:['admin']})
  expect(hasRole('staff')).toBe(true)
  setUser({id:'b',display_name:'乙',roles:['student']})
  expect(hasRole('staff')).toBe(false)
})

it('切换身份后忽略迟到的提醒', async () => {
  const {alerts,syncAlerts} = await import('../src/ticketAlerts')
  const {setUser} = await import('../src/session')
  setUser({id:'worker',display_name:'甲',roles:['staff']})
  let finish!:(r:Response)=>void
  vi.stubGlobal('fetch',vi.fn(()=>new Promise<Response>(resolve=>{finish=resolve})))
  const pending = syncAlerts().catch(()=>null)
  setUser({id:'student',display_name:'乙',roles:['student']})
  finish(Response.json({mine:{},staff:{old:'red'},handling:['*'],dispatch:[]}))
  await pending
  expect(alerts.staff).toEqual({})
  expect(alerts.handling).toEqual([])
})

it('保留原处理人、接收人和随单问答', () => {
  const ticket = ticketSchema.parse({id:'1',title:'材料',confirmed_question:'需要什么材料？',
    status:'ASSIGNED',category:'ACADEMIC',description:null,assignee_id:'b',created_at:'2026-12-20',
    events:[{id:'e',event_type:'ASSIGNED',actor_display_name:'丙',previous_handler:'甲',
      next_handler:'乙',to_status:'ASSIGNED',created_at:'2026-12-20'}],
    context_snapshot:[{question:'需要什么材料？',answer:'申请表'}],replies:[]})
  expect(ticket.events?.[0]?.previous_handler).toBe('甲')
  expect(ticket.context_snapshot?.[0]?.answer).toBe('申请表')
})
