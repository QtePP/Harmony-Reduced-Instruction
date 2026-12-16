/** One short-lived CLI process per request. No daemon or shell command interpolation. */
import { spawn } from 'node:child_process'
import { accessSync, constants, readFileSync, realpathSync, statSync } from 'node:fs'
import { delimiter, dirname, isAbsolute, join } from 'node:path'
import { fileURLToPath } from 'node:url'

const root = dirname(fileURLToPath(import.meta.url))
export const version = JSON.parse(readFileSync(join(root, 'package.json'), 'utf8')).version
const windows = process.platform === 'win32'
const maxInput = 256 * 1024
const maxOutput = 2 * 1024 * 1024
const environment = { windowsHide: true, shell: false }

export function pythonCommand(env = process.env) {
  const candidates = []
  if (env.HRI_PYTHON) {
    if (!isAbsolute(env.HRI_PYTHON)) throw Error('HRI_PYTHON must be an absolute interpreter path')
    candidates.push(env.HRI_PYTHON)
  } else {
    const paths = (env.PATH || env.Path || '').split(delimiter)
      .map(p => p.replace(/^"|"$/g, '')).filter(p => isAbsolute(p) && p !== process.cwd())
    const names = windows ? ['py.exe', 'python.exe', 'python3.exe'] : ['python3', 'python']
    for (const name of names) for (const dir of paths) candidates.push(join(dir, name))
  }
  for (const path of candidates) {
    try {
      const exe = realpathSync(path)
      if (!statSync(exe).isFile() || (windows && !/\.exe$/i.test(exe))) continue
      accessSync(exe, constants.X_OK)
      const args = windows && /[\\/]py\.exe$/i.test(path) ? ['-3'] : []
      return { exe, argv: [...args, '-I', '-B', '-X', 'utf8', join(root, 'hri.py')] }
    } catch { /* skip non-existent or inaccessible candidates */ }
  }
  throw Error('Python 3.9+ unavailable. Set HRI_PYTHON to a trusted absolute interpreter path.')
}

export function launchCli(args) {
  const { exe, argv } = pythonCommand()
  return spawn(exe, [...argv, ...args], { ...environment, stdio: 'inherit' })
}

export function request(op, params = {}, options = {}) {
  const { device, plan_id: planId, execute, signal, timeoutMs = 120000 } = options
  signal?.throwIfAborted()
  const input = JSON.stringify({ op, params, device })
  if (Buffer.byteLength(input) > maxInput) throw Error('Request exceeds 256 KiB')
  const { exe, argv } = pythonCommand()
  argv.push('--json', 'call', '--file', '-')
  if (execute === true) {
    if (typeof planId !== 'string' || !/^[a-f0-9]{64}$/.test(planId)) throw Error('Missing preview plan_id')
    argv.push('--execute', '--plan-id', planId)
  }
  return new Promise((resolve, reject) => {
    const child = spawn(exe, argv, { ...environment, cwd: root, stdio: ['pipe', 'pipe', 'ignore'] })
    let total = 0, failure, killTimer
    const chunks = []
    function stop(reason) {
      if (failure) return
      failure = Error(reason)
      child.kill('SIGTERM')
      killTimer = setTimeout(() => child.kill('SIGKILL'), 3000)
      killTimer.unref()
    }
    const cancel = () => stop('Harmony RI cancelled. Verify device state before any further command.')
    const timer = setTimeout(() => stop('Harmony RI timed out. Do not repeat an unconfirmed action.'), timeoutMs)
    timer.unref()
    signal?.addEventListener('abort', cancel, { once: true })
    if (signal?.aborted) cancel()
    child.on('error', () => { failure ??= Error('Unable to start Python for Harmony RI') })
    child.stdin.on('error', () => stop('Python input pipe closed'))
    child.stdout.on('data', part => {
      total += part.length
      if (total > maxOutput) stop('Output exceeds 2 MiB. Narrow the query.')
      else chunks.push(part)
    })
    child.once('close', status => {
      clearTimeout(timer)
      clearTimeout(killTimer)
      signal?.removeEventListener('abort', cancel)
      if (failure) return reject(failure)
      let response
      try { response = JSON.parse(Buffer.concat(chunks).toString('utf8')) }
      catch { return reject(Error('Invalid response. Check Python 3.9+ and the plugin installation.')) }
      if (response?.version !== version || typeof response?.ok !== 'boolean' ||
          response.op !== op || status !== (response.ok ? 0 : 2)) {
        return reject(Error('Unexpected response from the local device CLI'))
      }
      resolve(response)
    })
    child.stdin.end(input)
  })
}
