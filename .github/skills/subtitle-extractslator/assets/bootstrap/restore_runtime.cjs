#!/usr/bin/env node
'use strict';

// Node.js 20+, no npm installation. Restore both public packages for this host.
const fs = require('node:fs');
const http = require('node:http');
const os = require('node:os');
const path = require('node:path');
const { setTimeout: wait } = require('node:timers/promises');
const { parseArgs } = require('node:util');
const { FLAT, PACKAGE_LIMIT, check, metadata, verifiedPackage, packageFiles } = require('./nuget.cjs');

const DEFAULT_SKILL = path.resolve(__dirname, '../..');
const VERSION = /^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(-beta)?$/;
const stat = file => fs.lstatSync(file, { throwIfNoEntry: false });

function detectRid(platform = process.platform, machine = os.machine(), env = process.env, libc) {
  if (platform === 'win32') machine = env.PROCESSOR_ARCHITEW6432 || env.PROCESSOR_ARCHITECTURE || machine;
  const arch = { x64: 'x64', amd64: 'x64', x86_64: 'x64', aarch64: 'arm64', arm64: 'arm64' }[machine.toLowerCase()];
  const system = { win32: 'win', darwin: 'osx', linux: 'linux' }[platform];
  check(arch && system, 'Unsupported platform: ' + platform + '/' + machine);
  if (platform === 'linux') {
    libc ??= process.report.getReport().header.glibcVersionRuntime ? 'glibc' : 'musl';
    check(['glibc', 'musl'].includes(libc), 'Unsupported libc: ' + libc);
  }
  return system + (platform === 'linux' && libc === 'musl' ? '-musl-' : '-') + arch;
}

function channelOf(version) {
  return typeof version === 'string' && VERSION.test(version) ? (version.endsWith('-beta') ? 'beta' : 'stable') : null;
}

function compareVersions(a, b) {
  const left = VERSION.exec(a), right = VERSION.exec(b);
  for (let i = 1; i <= 3; i++) {
    if (left[i] !== right[i]) return BigInt(left[i]) > BigInt(right[i]) ? 1 : -1;
  }
  return 0;
}

function latest(versions, channel) {
  check(Array.isArray(versions) && ['beta', 'stable'].includes(channel), 'Invalid version index or channel');
  const version = versions.filter(v => channelOf(v) === channel).sort(compareVersions).at(-1);
  check(version, 'NuGet has no ' + channel + ' version for this RID');
  return version;
}

function defaultCache() {
  const base = process.platform === 'win32'
    ? process.env.LOCALAPPDATA || path.join(os.homedir(), 'AppData', 'Local')
    : process.env.XDG_CACHE_HOME || path.join(os.homedir(), '.cache');
  return path.join(base, 'SubtitleExtractslator', 'runtime');
}

function ensureExternalCache(cache, skill) {
  let ancestor = cache;
  while (!stat(ancestor)) {
    check(ancestor !== path.dirname(ancestor), 'Cache root does not exist: ' + ancestor);
    ancestor = path.dirname(ancestor);
  }
  const realCache = path.resolve(fs.realpathSync(ancestor), path.relative(ancestor, cache));
  const relative = path.relative(fs.realpathSync(skill), realCache);
  check(relative === '..' || relative.startsWith('..' + path.sep) || path.isAbsolute(relative),
        'Runtime cache must be outside the installed skill');
  fs.mkdirSync(realCache, { recursive: true, mode: 0o700 });
  return realCache;
}

async function withLock(directory, action) {
  const lock = directory + '.lock';
  const deadline = Date.now() + 180000;
  for (;;) {
    try {
      fs.mkdirSync(lock);
      break;
    } catch (error) {
      if (error.code !== 'EEXIST') throw error;
      if (Date.now() - stat(lock)?.mtimeMs > 600000) {
        fs.rmSync(lock, { recursive: true, force: true });
        continue;
      }
      check(Date.now() < deadline, 'Timed out waiting for ' + lock);
      await wait(200);
    }
  }
  try {
    return await action();
  } finally {
    fs.rmSync(lock, { recursive: true, force: true });
  }
}

// Compare the entire installed tree with the catalog-verified archive. A version
// marker alone cannot detect a replaced executable or a corrupted documentation file.
function matches(directory, files, executable) {
  if (!stat(directory)?.isDirectory()) return false;
  const directories = [''];
  let found = 0;
  for (const prefix of directories) {
    for (const name of fs.readdirSync(path.join(directory, prefix))) {
      const key = prefix + name;
      const file = path.join(directory, key);
      const info = stat(file);
      if (info?.isDirectory()) {
        if (![...files.keys()].some(item => item.startsWith(key + '/'))) return false;
        directories.push(key + '/');
        continue;
      }
      if (!info?.isFile() || files.get(key)?.length !== info.size ||
          !fs.readFileSync(file).equals(files.get(key))) return false;
      if (key === executable && process.platform !== 'win32' && !(info.mode & 0o100)) return false;
      found++;
    }
  }
  return found === files.size;
}

function install(directory, bytes, files, executable) {
  const stage = fs.mkdtempSync(directory + '.stage-');
  const previous = stage + '.previous';
  try {
    fs.writeFileSync(path.join(stage, 'package.nupkg'), bytes, { mode: 0o600 });
    for (const [name, data] of files) {
      const file = path.join(stage, 'runtime', name);
      fs.mkdirSync(path.dirname(file), { recursive: true, mode: 0o700 });
      fs.writeFileSync(file, data, { flag: 'wx', mode: name === executable ? 0o700 : 0o600 });
    }
    if (stat(directory)) fs.renameSync(directory, previous);
    try {
      fs.renameSync(stage, directory);
    } catch (error) {
      if (stat(previous)) fs.renameSync(previous, directory);
      throw error;
    }
    fs.rmSync(previous, { recursive: true, force: true });
  } finally {
    fs.rmSync(stage, { recursive: true, force: true });
  }
}

async function restorePackage(cache, rid, id, version, name, pin) {
  for (const segment of ['nuget', id.toLowerCase()]) {
    cache = path.join(cache, segment);
    fs.mkdirSync(cache, { recursive: true, mode: 0o700 });
    check(stat(cache)?.isDirectory(), 'Invalid runtime cache directory: ' + cache);
  }
  const directory = path.join(cache, version);
  const executable = name + (rid.startsWith('win-') ? '.exe' : '');
  const runtime = path.join(directory, 'runtime');
  return withLock(directory, async () => {
    const archive = path.join(directory, 'package.nupkg');
    const info = stat(directory)?.isDirectory() && stat(archive);
    const cached = info && info.isFile() && info.size <= PACKAGE_LIMIT ? fs.readFileSync(archive) : null;
    const bytes = await verifiedPackage(id, version, pin, cached);
    const files = packageFiles(bytes, id, version, rid, executable);
    if (bytes !== cached || !matches(runtime, files, executable)) install(directory, bytes, files, executable);
    return path.join(runtime, executable);
  });
}

async function restore({ channel, update = false, cacheRoot = defaultCache() } = {}) {
  const rid = detectRid();
  const lock = JSON.parse(fs.readFileSync(path.join(DEFAULT_SKILL, 'assets/so-workflow/so-package-lock.json'), 'utf8'));
  const loomId = 'Techne.Loom.Runtime.Rust.' + rid;
  const loomVersion = lock.resolved_version;
  const pin = lock.runtime_restore?.packages?.[rid];
  const selection = lock.runtime_implementation_selection;
  // Loom 0.5.28 uses the same new_beta_so_workflow field on stable and beta.
  const workflow = selection?.new_beta_so_workflow;
  check(selection?.new_cli_and_mcp === 'rust-only' && selection.beta_new_cli_and_mcp === 'rust-only' &&
        selection.rust_package_id_template === 'Techne.Loom.Runtime.Rust.{rid}' &&
        selection.rust_absence_fallback === 'disabled' && selection.failure_is_absence === false &&
        workflow?.runtime_binding === 'rust-so' && workflow.expression_language === 'lua' &&
        workflow.expression_language_version === '5.4' &&
        workflow.template === 'assets/so-workflow/subtitle-extractslator--so-template.lua.json' &&
        workflow.contract === 'assets/so-workflow/contract.lua.json' && lock.runtime_restore?.allow_fallback === false,
        'The Loom lock must require Rust and Lua 5.4 for both CLI and MCP with no fallback');
  check(lock.package_id === 'Techne.Loom.Runtime.Rust.<rid>' && lock.channel === 'stable' &&
        channelOf(loomVersion) === 'stable' && lock.runtime_restore?.source === 'nuget' && pin?.package_id === loomId,
        'Missing or invalid public stable Rust Loom lock for ' + rid);

  const source = fs.readFileSync(path.join(DEFAULT_SKILL, 'SKILL.md'), 'utf8').replace(/^\uFEFF/, '').replaceAll('\r\n', '\n');
  const front = /^---\n([\s\S]+?)\n---(?:\n|$)/.exec(source)?.[1] ?? '';
  const fields = /^metadata:[ \t]*\n((?:[ \t]+[^\n]*\n?)+)/m.exec(front)?.[1] ?? '';
  const known = /^[ \t]+version:[ \t]*["']?([0-9.a-z-]+)["']?[ \t]*$/m.exec(fields)?.[1];
  const declared = /^[ \t]+channel:[ \t]*["']?(beta|stable)["']?[ \t]*$/m.exec(fields)?.[1];
  check(declared && channelOf(known) === declared, 'Invalid SKILL.md metadata.version or metadata.channel');
  channel ??= declared;
  check(['beta', 'stable'].includes(channel), 'Expected --channel beta or stable');
  const cliId = 'SubtitleExtractslator.Cli.' + rid;
  const cache = ensureExternalCache(path.resolve(cacheRoot), DEFAULT_SKILL);
  const restoreCli = version => restorePackage(cache, rid, cliId, version, 'SubtitleExtractslator.Cli');
  async function discover() {
    const index = await metadata(FLAT + cliId.toLowerCase() + '/index.json');
    return latest(index.versions, channel);
  }
  let cliVersion = known;
  // Start both direct restores before discovery. Wait for both locks to be
  // released even if one of the two public packages is unavailable.
  const pair = await Promise.allSettled([
    restorePackage(cache, rid, loomId, loomVersion, 'loom', pin),
    channel === declared ? restoreCli(known) : discover().then(version => {
      cliVersion = version;
      return restoreCli(version);
    }),
  ]);
  for (const result of pair) if (result.status === 'rejected') throw result.reason;
  const loom = pair[0].value;
  let cli = pair[1].value;
  if (update && channel === declared) {
    const published = await discover();
    if (compareVersions(published, known) < 0) {
      console.error('NuGet index is behind SKILL.md (' + published + '). Keeping verified CLI ' + known + '.');
    } else if (published !== known) {
      cli = await restoreCli(published);
      cliVersion = published;
    }
  }
  return { loom, cli, loom_version: loomVersion, cli_version: cliVersion, rid };
}

if (require.main === module) {
  (async () => {
    http.setGlobalProxyFromEnv?.();
    const { values } = parseArgs({ options: {
      channel: { type: 'string' }, update: { type: 'boolean' }, 'cache-root': { type: 'string' },
    } });
    const result = await restore({ channel: values.channel, update: values.update, cacheRoot: values['cache-root'] });
    console.log(JSON.stringify(result));
  })().catch(error => {
    console.error('Runtime restore failed: ' + error.message + (error.cause?.code ? ' (' + error.cause.code + ')' : ''));
    process.exitCode = 1;
  });
}

module.exports = { detectRid, latest, restore };
