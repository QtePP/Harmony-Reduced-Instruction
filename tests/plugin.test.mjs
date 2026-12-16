import assert from 'node:assert/strict'
import {test} from 'node:test'
import {readFileSync} from 'node:fs'
import {apply, inject} from '../index.mjs'
import {request, pythonCommand,version} from '../adapter.mjs'

function host(approval) {
  let registered
  const remove=[]
  apply({
    get: key=>key==='approval'?approval:undefined,
    tools:{register(t){assert.equal(registered,undefined);registered=t;return ()=>{registered=undefined}}},
    effect(g){for(const dispose of g())remove.unshift(dispose)}
  })
  return {get tool(){return registered},dispose(){remove.forEach(stop=>stop())}}
}

const dev='dev-000000000000'
const op='swipe', params={direction:'left',speed:1200}
const exec={agent:{},callId:'test-turn',signal:new AbortController().signal}
test('manifest and Python catalog agree with the one native tool',async()=>{
  const pkg=JSON.parse(readFileSync(new URL('../package.json',import.meta.url)))
  const ctx=host(),t=ctx.tool
  assert.equal(version,pkg.version)
  assert.equal(t.name,'harmony_ri')
  assert.deepEqual(inject,['tools'])
  const result=JSON.parse(await t.execute({op:'catalog'}))
  assert.equal(result.data.length,22)
  assert.deepEqual([...t.parameters.properties.op.enum].sort(),['catalog',...result.data.map(o=>o.name)].sort())
  assert.deepEqual(result.scene_steps,['expect','mark','wait'])
  for(const name of result.scene_steps){
    const item=JSON.parse(await t.execute({op:'catalog',params:{name}}))
    assert.equal(item.data[0].scene_only,true)
  }
  const res=await t.execute({op,params,device:dev})
  assert.deepEqual(JSON.parse(res),await request(op,params,{device:dev}))
  assert.deepEqual(t.output.render({},res),[{type:'text',text:res}])
  ctx.dispose()
  assert.equal(ctx.tool,undefined)
  await assert.rejects(t.execute({op,params}))
})
test('explicit live approval required and stale previews cannot trigger an approval',async()=>{
  let called=0
  const c=host({async request(q){
    called++
    assert.equal(q.agent,exec.agent)
    assert.equal(q.toolName,'harmony_ri')
    assert.ok(q.reason.includes('swipe'))
    return 'rejected'
  }})
  const plan_id=JSON.parse(await c.tool.execute({op,device:dev,params})).data.plan_id
  const approved={op,params,device:dev,execute:true,plan_id}
  await assert.rejects(c.tool.execute({...approved,params:{direction:'right'}},exec),/changed/)
  await assert.rejects(c.tool.execute({...approved,device:'dev-111111111111'},exec),/changed/)
  await assert.rejects(c.tool.execute(approved),/live DSH/)
  assert.equal(called,0)
  await assert.rejects(c.tool.execute(approved,exec),/did not approve/)
  assert.equal(called,1)
  c.dispose()
})
test('untrusted arguments cannot inject execution flags, commands, selectors or paths',async()=>{
  const c=host()
  for(const bad of [{op:'shell'}, {op:'call'}, {op:'tap',args:{}}, {op,params:{execute:true}},
    {op,params:{device:dev}}, {op,params:{plan_id:'a'.repeat(64)}}, {op,device:'--help'},
    {op,params,execute:1}, {op:'run',execute:true}, {op:'run',file:'/local'}]){
    await assert.rejects(c.tool.execute(bad))
  }
  for (const item of [{op:'logs',params:{tag:'test'}},{op:'screenshot'},{op:'layout',params:{include_text:true}}]){
    await assert.rejects(c.tool.execute(item,exec),/approval/)
  }
  assert.throws(()=>pythonCommand({HRI_PYTHON:'./untrusted'}),/absolute/)
  assert.throws(()=>request('catalog',{name:'x'.repeat(270000)}),/256 KiB/)
  c.dispose()
})
test('unloading cancels pending work and refuses stale requests',async()=>{
  const c=host()
  const p=c.tool.execute({op:'catalog'})
  await assert.rejects(c.tool.execute({op:'doctor'}),/busy/)
  c.dispose()
  await assert.rejects(p,/cancelled/)
})
test('DSH preview is local and does not echo user text or payload',async()=>{
  const c=host()
  for(const item of [{op:'input',params:{value:'AlwaysHidden'}},{op:'roundtrip',params:{payload:{token:'AlwaysHidden'}}}]){
    const out=await c.tool.execute({...item,device:dev})
    assert.ok(!out.includes('AlwaysHidden'))
    assert.equal(JSON.parse(out).data.device_contacted,false)
  }
  c.dispose()
})
