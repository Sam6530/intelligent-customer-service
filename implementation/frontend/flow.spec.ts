import {test,expect} from '@playwright/test'

test('V0 契约自测：身份、重试、刷新读回、无依据及退出',async({page})=>{
  let signed=false, failRead=true, reads=0
  const ids:string[]=[], tokens:string[]=[], turns:object[]=[]
  await page.route('**/api/**',async route=>{
    const req=route.request(), url=new URL(req.url()).pathname.slice(4)
    const reply=(json:object,status=200)=>route.fulfill({json,status})
    if(req.method()==='POST') tokens.push(req.headers()['x-csrf-token'])
    if(url==='/auth/csrf') return reply({csrf_token:signed?'student':'guest'})
    if(url==='/auth/login') {
      signed=req.postDataJSON().password==='example'
      if(!signed) return reply({error:{code:'INVALID_CREDENTIALS'}},401)
    }
    if(!signed) return reply({error:{code:'AUTH_REQUIRED'}},401)
    if(url==='/auth/logout'){signed=false;return reply({ok:true})}
    if(url.startsWith('/auth/')) return reply({id:'u',display_name:'学生',roles:['student']})
    const conv={id:'demo',title:'咨询'}
    if(url==='/conversations') return reply(conv,201)
    if(url==='/conversations/demo/messages'){
      const {question,request_id}=req.postDataJSON()
      ids.push(request_id)
      if(ids.length===1) return route.abort()
      const ok=question.includes('校园卡')
      const turn={question_id:'q'+ids.length,answer_id:'a'+ids.length,question,
        status:ok?'ANSWERED':'NO_EVIDENCE',answer:ok?'请到演示服务大厅一号窗口补办校园卡。':'暂无相关依据',
        citations:ok?[{title:'校园卡补办指南',source:'合成示例',excerpt:'一号窗口',knowledge_id:'guide_card',version:1,chunk_id:'card_1'}]:[]}
      turns.push(turn)
      return reply(turn)
    }
    if(url!=='/conversations/demo') return reply({},404)
    reads++
    if(failRead){failRead=false;return reply({},500)}
    return reply({...conv,turns})
  })
  await page.goto('/')
  const click=(name:string)=>page.getByRole('button',{name}).click()
  await page.getByPlaceholder('输入账号').fill('student_alice')
  await page.getByPlaceholder('输入密码').fill('wrong')
  await click('登录')
  await expect(page.getByRole('alert')).toHaveText('账号或密码不正确')
  await page.getByPlaceholder('输入密码').fill('example')
  await click('登录')
  const box=page.locator('textarea')
  await box.fill('校园卡在哪里补办？')
  await click('发送')
  await expect(page.getByRole('alert')).toContainText('连接失败')
  await expect(box).toHaveValue('校园卡在哪里补办？')
  await click('发送')
  await expect(page.getByRole('alert')).toHaveText('已发送，刷新失败')
  expect(ids[0]).toBeTruthy()
  expect(ids[0]).toBe(ids[1])
  await expect(box).toHaveValue('')
  await page.reload()
  await expect(page.locator('aside')).toContainText('校园卡补办指南')
  expect(reads).toBe(2)
  await expect(page.locator('article')).toHaveCount(1)
  await box.fill('图书馆几点关门？')
  await click('发送')
  await expect(page.getByText('暂无相关依据')).toBeVisible()
  expect(ids[2]).not.toBe(ids[1])
  await expect(page.locator('article').last().locator('aside')).toHaveCount(0)
  await click('退出')
  await expect(page.getByPlaceholder('输入账号')).toBeVisible()
  await expect(page.locator('article')).toHaveCount(0)
  await expect(page).toHaveURL('http://127.0.0.1:5193/')
  expect(tokens).toEqual(['guest','guest','student','student','student','student','student'])
})
