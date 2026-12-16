import { readFileSync } from 'node:fs'
import { isDeepStrictEqual } from 'node:util'

function makeIndex(commit, seconds) {
  if (typeof commit !== 'string' || !/^[0-9a-f]{40}$/.test(commit)) {
    throw new Error('Expected a full lowercase 40-hex Git commit SHA.')
  }
  if (!/^(0|[1-9]\d{0,10})$/.test(seconds)) {
    throw new Error('Expected an integer Unix timestamp in seconds, 0 <= value < 10^11.')
  }
  const pkg = JSON.parse(readFileSync(new URL('../package.json', import.meta.url), 'utf8'))
  if (pkg.name !== 'dsh-harmony-ri' || !pkg.dsh?.bundle?.patch) {
    throw new Error('Expected the dsh-harmony-ri bundle at the repository root.')
  }
  const source = pkg.repository?.url
  if (pkg.repository?.type !== 'git' || typeof source !== 'string' ||
      !/^https:\/\/github\.com\/QtePP\/[a-zA-Z0-9_.-]+\.git$/.test(source)) {
    throw new Error('Expected an HTTPS GitHub source under QtePP.')
  }
  const repository = source.slice(0, -4)
  if (pkg.homepage !== repository + '#readme') throw new Error('Repository and homepage differ.')
  const dsh = pkg.engines?.dsh
  return {
    format: 1,
    title: { en: 'Harmony RI for DSH', zh: 'Harmony RI 插件索引' },
    plugins: [{
      name: pkg.name,
      title: { en: 'Harmony Reduced Instruction', zh: '鸿蒙精简指令集' },
      description: {
        en: 'Use harmony_ri to preview and run taps and swipes, inspect controls and read HarmonyOS logs.',
        zh: '用 harmony_ri 预演和执行点击、滑动等动作，检查鸿蒙设备控件，读取 HiLog 日志。',
      },
      repository: { url: repository },
      versions: [{
        version: pkg.version,
        publishTimestamp: Number(seconds),
        source: { type: 'git', url: pkg.repository.url, commit },
        ...(dsh === undefined ? {} : { engines: { dsh } }),
      }],
    }],
  }
}

try {
  const args = process.argv.slice(2)
  if (args.length !== 2) {
    throw new Error('Usage: node scripts/market.mjs <commit> <unix-seconds> | --check <file-or->')
  }
  if (args[0] === '--check') {
    const input = JSON.parse(readFileSync(args[1] === '-' ? 0 : args[1], 'utf8'))
    const version = input?.plugins?.[0]?.versions?.[0]
    const expected = makeIndex(version?.source?.commit, version?.publishTimestamp)
    if (!isDeepStrictEqual(input, expected)) {
      throw new Error('Index differs from this release. Check the bundle, source and version.')
    }
  } else {
    process.stdout.write(JSON.stringify(makeIndex(...args), null, 2) + '\n')
  }
} catch (error) {
  if (error.code) console.error('Could not read the package or index file (' + error.code + ').')
  else console.error(error instanceof SyntaxError ? 'Invalid JSON.' : error.message)
  process.exitCode = 1
}
