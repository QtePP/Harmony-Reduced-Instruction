/** Offline integration check using a trusted, built DSH source tree. No profile boot. */
import assert from 'node:assert/strict'
import { spawnSync } from 'node:child_process'
import { copyFileSync, existsSync, mkdirSync, mkdtempSync, readdirSync, readFileSync, realpathSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'
import { parseArgs } from 'node:util'
import { pythonCommand } from '../adapter.mjs'

const root = dirname(dirname(fileURLToPath(import.meta.url)))
const manifest = dir => JSON.parse(readFileSync(join(dir, 'package.json'), 'utf8'))
const pkg = manifest(root)
const usage = 'node scripts/host-check.mjs --dsh-root <built DSH checkout>'

function stage(profile) {
  assert.match(pkg.name, /^(?:@[a-z0-9.-]+\/)?[a-z0-9-]+$/)
  const dest = join(profile, 'node_modules', pkg.name)
  mkdirSync(join(dest, 'harmony_ri'), { recursive: true })
  const python = readdirSync(join(root, 'harmony_ri')).filter(f => f.endsWith('.py'))
  for (const file of ['package.json', 'cordis.patch.yml', 'index.mjs', 'adapter.mjs', 'hri.py',
    ...python.map(f => join('harmony_ri', f))]) {
    copyFileSync(join(root, file), join(dest, file))
  }
  return dest
}

async function checkRegistry(ctx, plugin, config) {
  const name = 'harmony_ri'
  const visible = () => (ctx.tools.schemas?.() ?? ctx.tools.getAll()).map(t => t.name)
  const previous = visible()
  const fiber = ctx.plugin(plugin, config)
  await fiber
  assert.deepEqual(visible().filter(t => !previous.includes(t)), [name])
  const definition = ctx.tools.get(name)
  assert.equal(definition.parameters.type, 'object')
  assert.ok(definition.parameters.required.includes('op'))
  assert.ok(definition.parameters.properties.op.enum.includes('catalog'))

  let sequence = 0
  async function dispatch(args) {
    const call = { type: 'tool-call', name, id: 'offline-' + ++sequence, arguments: JSON.stringify(args) }
    const res = await ctx.tools.execute({ calls: [call], signal: AbortSignal.timeout(10000) })
    assert.equal(res.results.length, 1)
    return res.results[0].result
  }
  async function value(args) {
    const res = await dispatch(args)
    assert.equal(res.isError, false, res.error?.message)
    assert.equal(typeof res.value, 'string')
    assert.ok(res.content.some(block => block.type === 'text' && block.text === res.value))
    const reply = JSON.parse(res.value)
    assert.equal(reply.ok, true)
    assert.equal(reply.op, args.op)
    assert.equal(reply.version, pkg.version)
    return reply.data
  }

  const query = { op: 'catalog', params: { name: 'swipe' } }
  const schema = await value(query)
  assert.deepEqual(schema.map(row => row.name), ['swipe'])
  const input = { op: 'swipe', params: { direction: 'right', speed: 1200 } }
  const preview = await value(input)
  assert.equal(preview.preview, true)
  assert.equal(preview.device_contacted, false)
  assert.equal(preview.ready, false)
  assert.match(preview.plan_id, /^[a-f0-9]{64}$/)
  assert.equal((await value(input)).plan_id, preview.plan_id)
  assert.equal((await dispatch({})).isError, true)

  // Ask for the harmless catalog through the host's policy pipeline. No user or approval service exists.
  const reason = 'offline approval required'
  const removeGate = ctx.on('tools/pre-execute', async (exec, next) =>
    exec.name === name ? { kind: 'ask', reason } : next())
  try {
    const blocked = await dispatch(query)
    assert.equal(blocked.isError, true)
    assert.equal(blocked.error.message, reason)
  } finally {
    removeGate()
  }
  await fiber.dispose()
  assert.deepEqual(visible(), previous)
  assert.equal((await dispatch(query)).isError, true)
  return { tool: name, catalog: schema[0].name, preview: true, device_contacted: false,
    invalidRejected: true, missingApprovalDenied: true, unloaded: true, afterDisposeRejected: true }
}

// Imported only by the isolated child. Load the checkout's runtime copies, including its own Cordis.
export async function verify(checkout, profile, loadPlugin) {
  const core = join(checkout, 'packages', 'core')
  const tools = join(core, 'tools')
  const peer = name => join(tools, 'node_modules', '@deepseek-ai', name)
  async function built(dir) {
    const file = resolve(dir, manifest(dir).main ?? 'lib/index.js')
    if (!existsSync(file)) throw Error('Missing built entry for ' + manifest(dir).name)
    return import(pathToFileURL(file).href)
  }
  const boot = await built(join(checkout, 'packages', 'boot', 'app-boot'))
  const version = manifest(tools).version
  assert.equal(boot.evaluatePluginCompatibility(pkg, {}, version), undefined, 'Incompatible DSH version')
  const folder = join(profile, 'node_modules', pkg.name)
  const layers = boot.bundlePatchPaths(folder, pkg.dsh.bundle).map(file => boot.loadOverlayPatches(pkg.name, file))
  const entries = boot.composeEntries(layers, warning => { throw Error(warning) })
  assert.equal(entries.length, 1)
  const [row] = entries
  assert.equal(row.name, pkg.name)
  assert.ok(row.id && !row.disabled)
  const plugin = await loadPlugin(row.name)
  assert.equal(plugin.name, pkg.name)
  assert.ok(plugin.inject.includes('tools'))

  const { Context } = await built(peer('cordis'))
  const { default: Tools } = await built(tools)
  const { default: SystemPrompt } = await built(peer('dsh-system-prompt'))
  const ctx = new Context()
  try {
    const registry = typeof Tools.prototype.setRoot === 'function'
    if (registry) {
      await ctx.plugin((await built(peer('dsh-session-data'))).SessionDataService)
      await ctx.plugin((await built(peer('dsh-session-projection'))).default)
    }
    await ctx.plugin(SystemPrompt)
    await ctx.plugin(Tools)
    await ctx.plugin(await built(peer(registry ? 'dsh-tool-registry-native' : 'dsh-tool-executor-native')))
    const checked = await checkRegistry(ctx, plugin, row.config ?? {})
    return { ok: true, plugin: pkg.name, version: pkg.version, host: version, patch: row.id, ...checked }
  } finally {
    await ctx.fiber.dispose()
  }
}

function main() {
  const { values } = parseArgs({ options: { 'dsh-root': { type: 'string' }, help: { type: 'boolean' } } })
  if (values.help) return console.log(usage)
  if (!values['dsh-root']) throw Error(usage)
  const checkout = realpathSync(values['dsh-root'])
  const { exe } = pythonCommand()
  const home = mkdtempSync(join(tmpdir(), 'hri-host-'))
  try {
    const profile = join(home, 'profiles', 'offline')
    stage(profile)
    const runner = join(profile, 'check.mjs')
    writeFileSync(runner, 'import { verify } from ' + JSON.stringify(import.meta.url) +
      '\nconsole.log(JSON.stringify(await verify(process.argv[2], process.cwd(), name => import(name))))\n')
    const env = { HOME: home, USERPROFILE: home, TMPDIR: home, TMP: home, TEMP: home,
      APPDATA: home, LOCALAPPDATA: home, DSH_HOME: home, HARMONY_RI_HOME: home,
      HARMONY_DEVICE_HOME: home, HRI_PYTHON: exe, HARMONY_HDC: join(home, 'hdc-unavailable'),
      PATH: dirname(exe) }
    if (process.platform === 'win32') env.SystemRoot = process.env.SystemRoot
    const result = spawnSync(process.execPath, [runner, checkout], {
      cwd: profile, env, stdio: ['ignore', 'inherit', 'inherit'], shell: false, timeout: 45000,
    })
    if (result.error) throw result.error
    if (result.status !== 0) throw Error('DSH host smoke failed. Check the local build and dependency links.')
  } finally {
    rmSync(home, { force: true, recursive: true, maxRetries: 3 })
  }
}

if (process.argv[1] && realpathSync(process.argv[1]) === fileURLToPath(import.meta.url)) {
  try { main() } catch (error) {
    console.error(error.message)
    process.exitCode = 1
  }
}
