import assert from 'node:assert/strict'
import {apply} from '../index.mjs'
import {request} from '../adapter.mjs'

export function fixture(approval) {
  const tools = new Map(), cleanups = []
  apply({
    get: key => key==='approval'?approval:undefined,
    tools: {register(tool) {tools.set(tool.name,tool);return ()=>tools.delete(tool.name)}},
    effect(generator){for (const stop of generator()) cleanups.unshift(stop)}
  })
  return {tools, tool:tools.get('harmony_ri'), close:()=>cleanups.forEach(dispose=>dispose())}
}
const app=fixture()
try {
  assert.deepEqual([...app.tools.keys()],['harmony_ri'])
  const op = 'swipe'
  const params = {direction:'right', speed:1200}
  const preview = JSON.parse(await app.tool.execute({op,params}))
  assert.equal(preview.data.device_contacted,false)
  assert.equal(preview.data.preview,true)
  assert.equal(preview.data.ready,false)
  assert.equal(preview.data.plan_id,(await request(op,params)).data.plan_id)
  console.log('Harmony RI offline preview OK')
} finally {
  app.close()
}
assert.equal(app.tools.size,0)
