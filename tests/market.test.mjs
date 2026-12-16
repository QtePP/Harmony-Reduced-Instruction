import assert from 'node:assert/strict'
import { spawnSync } from 'node:child_process'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import { fileURLToPath, pathToFileURL } from 'node:url'

const script = fileURLToPath(new URL('../scripts/market.mjs', import.meta.url))
const pkg = JSON.parse(readFileSync(new URL('../package.json', import.meta.url), 'utf8'))
const source = 'https://github.com/QtePP/Harmony-Reduced-Instruction.git'
const sha = '0123456789abcdef0123456789abcdef01234567'
const seconds = '1780000000'

function run(args, input) {
  const result = spawnSync(process.execPath, [script, ...args], { input, encoding: 'utf8' })
  assert.ifError(result.error)
  return result
}

function generate() {
  const result = run([sha, seconds])
  assert.equal(result.status, 0, result.stderr)
  assert.equal(result.stderr, '')
  return result.stdout
}

test('installation URLs, homepage and checkout folder use the same published repository', () => {
  const web = source.slice(0, -4)
  const slug = web.split('github.com/')[1]
  const rawIndex = 'https://raw.githubusercontent.com/' + slug + '/main/dsh-market.json'
  const read = name => readFileSync(new URL('../' + name, import.meta.url), 'utf8')
  assert.equal(pkg.repository.url, source)
  assert.equal(pkg.homepage, web + '#readme')
  assert.ok(read('README.md').includes('git clone ' + source))
  assert.ok(read('README.md').includes('cd ' + slug.split('/')[1]))
  for (const name of ['README.md', 'docs/market.md']) {
    const doc = read(name)
    assert.ok(doc.includes(rawIndex))
    for (const match of doc.matchAll(/https:\/\/(?:raw\.githubusercontent\.com|github\.com)\/QtePP\/([\w.-]+)/g)) {
      assert.equal(match[1].replace(/\.git$/, ''), slug.split('/')[1])
    }
  }
})

test('generate one reproducible format-1 Git bundle from the package manifest', () => {
  const output = generate()
  assert.equal(output, generate())
  const index = JSON.parse(output)
  assert.equal(index.format, 1)
  assert.ok(index.title.en && index.title.zh)
  assert.equal(index.plugins.length, 1)
  const [plugin] = index.plugins
  assert.equal(plugin.name, 'dsh-harmony-ri')
  assert.equal(plugin.name, pkg.name)
  assert.deepEqual(pkg.dsh.gpp.capabilities.tools, ['harmony_ri'])
  assert.match(plugin.description.zh, /harmony_ri/)
  assert.equal(plugin.versions.length, 1)
  const [version] = plugin.versions
  assert.equal(version.version, pkg.version)
  assert.equal(version.engines?.dsh, pkg.engines?.dsh)
  assert.equal(version.publishTimestamp, Number(seconds))
  assert.deepEqual(version.source, { type: 'git', url: source, commit: sha })
  assert.equal(run(['--check', '-'], output).status, 0)
})

test('reject unpinned sources, malformed timestamps, extra or missing arguments', () => {
  for (const args of [
    [], [sha], [sha, seconds, 'extra'], ['main', seconds], [sha.slice(1), seconds],
    [sha.toUpperCase(), seconds], [sha, '-1'], [sha, '1.5'], [sha, '1e9'],
    [sha, '100000000000'], [sha, seconds + '000'],
  ]) {
    const result = run(args)
    assert.equal(result.status, 1)
    assert.equal(result.stdout, '')
    assert.ok(result.stderr)
  }
  for (const bound of ['0', '99999999999']) {
    assert.equal(run([sha, bound]).status, 0)
  }
})

test('offline release check rejects source substitution or version drift', () => {
  const index = JSON.parse(generate())
  for (const change of [
    v => { v.source.url = 'https://example.org/other/repo.git' },
    v => { v.version = '0.0.0' },
    v => { v.publishTimestamp = seconds },
    v => { v.source.commit = 'main' },
  ]) {
    const changed = structuredClone(index)
    change(changed.plugins[0].versions[0])
    assert.equal(run(['--check', '-'], JSON.stringify(changed)).status, 1)
  }
  assert.equal(run(['--check', '-'], '{').status, 1)
})

if (process.env.DSH_MARKET_VALIDATOR) {
  test('official DSH parser resolves the exact pinned pnpm install target', async () => {
    const { parseMarketIndex, marketInstallTarget } =
      await import(pathToFileURL(process.env.DSH_MARKET_VALIDATOR).href)
    const url = 'https://raw.githubusercontent.com/QtePP/Harmony-Reduced-Instruction/main/dsh-market.json'
    const index = parseMarketIndex(JSON.parse(generate()), url)
    const [plugin] = index.plugins
    assert.deepEqual(marketInstallTarget(plugin.name, plugin.versions[0]), {
      spec: 'git+' + source + '#' + sha,
    })
  })
}
