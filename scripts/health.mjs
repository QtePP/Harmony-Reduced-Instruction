import {request, version} from '../adapter.mjs'
try {
  const result = await request('catalog')
  if (!result.ok || !result.data.length) throw Error('Command catalog unavailable')
  console.log(JSON.stringify({
    ok:true, version, configSource:{python:process.env.HRI_PYTHON?'HRI_PYTHON':'PATH',hdc:process.env.HARMONY_HDC?'HARMONY_HDC':'auto'},
    capabilities:{tools:['harmony_ri'],commands:result.data.map(v=>v.name),scene_steps:result.scene_steps},
    device_contacted:false
  }))
} catch (e) {
  console.log(JSON.stringify({ok:false, version, error:e.message}))
  process.exitCode=2
}
