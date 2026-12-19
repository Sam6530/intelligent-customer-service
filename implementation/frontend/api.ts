export interface User { id:string; display_name:string; roles:string[] }
export interface Turn {
  question_id:string; answer_id:string; question:string; answer:string
  status:'ANSWERED'|'NO_EVIDENCE'
  citations:Array<{knowledge_id:string; chunk_id:string; version:number; title:string; source:string; excerpt:string}>
}
export class Failure extends Error {
  constructor(public status:number, message:string){ super(message) }
}
let token = ''
export function clearToken(){ token = '' }

export async function csrf(){
  clearToken()
  const data = await api<{csrf_token:string}>('/auth/csrf')
  if(!data.csrf_token) throw new Error('未获取安全令牌')
  token = data.csrf_token
}
export async function api<T>(path:string, body?:object):Promise<T>{
  if(body && !token) await csrf()
  const response = await fetch('/api'+path,{
    method: body ? 'POST':'GET', credentials:'same-origin', cache:'no-store',
    signal:AbortSignal.timeout(20000),
    headers:body ? {'Content-Type':'application/json','X-CSRF-Token':token} : {},
    body:JSON.stringify(body)
  }).catch(()=>{throw new Error('连接失败，请检查网络后重试。')})
  const data = await response.json().catch(()=>null)
  if(!response.ok){
    const code = data?.error?.code
    if(code==='CSRF_INVALID') clearToken()
    if(code==='INVALID_CREDENTIALS') throw new Failure(401,'账号或密码不正确')
    throw new Failure(response.status,response.status===401?'请重新登录':data?.error?.message || '服务暂不可用')
  }
  if(!data) throw new Error('服务返回的数据异常')
  return data
}
