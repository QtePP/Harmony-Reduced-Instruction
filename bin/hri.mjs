#!/usr/bin/env node
import { launchCli } from '../adapter.mjs'

try {
  const child = launchCli(process.argv.slice(2))
  child.once('error', () => { console.error('Unable to start Python for hri.'); process.exitCode = 2 })
  child.once('exit', status => { process.exitCode = status ?? 2 })
} catch (error) {
  console.error(error.message)
  process.exitCode = 2
}
