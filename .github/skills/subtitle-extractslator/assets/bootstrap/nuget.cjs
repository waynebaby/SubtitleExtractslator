'use strict';

// NuGet.org provides the digest of the signed .nupkg in its V3 catalog.
const { createHash } = require('node:crypto');
const { setTimeout: wait } = require('node:timers/promises');
const { inflateRawSync } = require('node:zlib');

const ORIGIN = 'https://api.nuget.org';
const FLAT = ORIGIN + '/v3-flatcontainer/';
const PACKAGE_LIMIT = 128 * 1024 * 1024;

function check(ok, reason) {
  if (!ok) throw new Error(reason);
}

async function download(url, limit) {
  const response = await fetch(url, {
    redirect: 'error', signal: AbortSignal.timeout(90000),
    headers: { 'user-agent': 'SubtitleExtractslator-Runtime-Bootstrap/2' },
  });
  if (response.status !== 200) {
    await response.body?.cancel();
    throw Object.assign(new Error('NuGet HTTP ' + response.status + ' ' + url), { status: response.status });
  }
  check(Number(response.headers.get('content-length')) <= limit, 'NuGet response too large');
  const chunks = [];
  let total = 0;
  for await (const chunk of response.body) {
    total += chunk.length;
    check(total <= limit, 'NuGet response too large');
    chunks.push(chunk);
  }
  return Buffer.concat(chunks);
}

async function metadata(url) {
  return JSON.parse((await download(url, 1024 * 1024)).toString('utf8').replace(/^\uFEFF/, ''));
}

// Keep the bytes while registration catches up. Only the release job waits
// for the initial download. An installed skill never retries a missing host.
async function untilVisible(read, deadline, forVerification) {
  for (let attempt = 0; ; attempt++) {
    try {
      return await read();
    } catch (error) {
      if (error.status !== 404) throw error;
      const delay = deadline ? Math.min(15000, deadline - Date.now()) :
        (forVerification && attempt < 2 ? (attempt + 1) * 1000 : 0);
      if (delay <= 0) {
        if (forVerification) error.message += ' (package available, verification pending)';
        throw error;
      }
      if (deadline && attempt % 4 === 0) console.error('Waiting for publication:', error.message);
      await wait(delay);
    }
  }
}

async function catalog(key, version, pin, deadline) {
  const registration = ORIGIN + '/v3/registration5-gz-semver2/' + key + '/' + version + '.json';
  const leaf = await untilVisible(() => metadata(registration), deadline, true);
  const url = new URL(leaf.catalogEntry);
  check(leaf.listed === true && url.origin === ORIGIN && url.pathname.startsWith('/v3/catalog0/')
        && !url.username && !url.password && !url.search && !url.hash, 'Untrusted NuGet catalog URL or unlisted package');
  const item = await untilVisible(() => metadata(url.href), deadline, true);
  check(item.id?.toLowerCase() === key && item.version === version && item.listed === true,
        'NuGet catalog package ID/version mismatch');
  check(item.packageHashAlgorithm === 'SHA512' && /^[A-Za-z0-9+/]{86}==$/.test(item.packageHash)
        && Number.isSafeInteger(item.packageSize) && item.packageSize > 0 && item.packageSize <= PACKAGE_LIMIT,
        'Invalid NuGet catalog SHA-512 or size');
  if (pin) {
    check(pin.package_id.toLowerCase() === key && pin.sha512 === item.packageHash && pin.size_bytes === item.packageSize,
          'Loom package lock does not match NuGet catalog');
  }
  return item;
}

async function verifiedPackage(id, version, pin, cached, deadline) {
  const key = id.toLowerCase();
  const url = FLAT + key + '/' + version + '/' + key + '.' + version + '.nupkg';
  // For a known version start with the exact package URL, even if index.json is stale.
  const bytes = cached ?? await untilVisible(() => download(url, PACKAGE_LIMIT), deadline, false);
  const item = await catalog(key, version, pin, deadline);
  const matches = data => data.length === item.packageSize &&
    createHash('sha512').update(data).digest('base64') === item.packageHash;
  if (matches(bytes)) return bytes;
  check(cached, 'Downloaded NuGet package failed SHA-512 or size verification: ' + id);
  const fresh = await download(url, PACKAGE_LIMIT);
  check(matches(fresh), 'Replacement NuGet package failed SHA-512 or size verification: ' + id);
  return fresh;
}

// Small, single-disk NuGet ZIPs only. Never pass archive-controlled paths to an
// external extractor. Reject unsupported entries, aliases and traversal before writing.
function packageFiles(bytes, id, version, rid, executable) {
  const end = bytes.length - 22;
  check(end >= 0 && bytes.readUInt32LE(end) === 0x06054b50 && bytes.readUInt16LE(end + 20) === 0 &&
        bytes.readUInt32LE(end + 4) === 0, 'Unsupported NuGet ZIP trailer');
  const count = bytes.readUInt16LE(end + 10);
  const directory = bytes.readUInt32LE(end + 16);
  check(count <= 4096 && bytes.readUInt16LE(end + 8) === count &&
        directory + bytes.readUInt32LE(end + 12) === end, 'Invalid NuGet ZIP directory');
  const prefix = 'tools/' + rid + '/';
  const files = new Map();
  const seen = new Set();
  let offset = directory, total = 0, nuspec, signed = false;
  for (let index = 0; index < count; index++) {
    check(bytes.readUInt32LE(offset) === 0x02014b50, 'Invalid NuGet ZIP entry');
    const nameLength = bytes.readUInt16LE(offset + 28);
    const name = bytes.toString('utf8', offset + 46, offset + 46 + nameLength);
    const method = bytes.readUInt16LE(offset + 10);
    const compressed = bytes.readUInt32LE(offset + 20);
    const size = bytes.readUInt32LE(offset + 24);
    const header = bytes.readUInt32LE(offset + 42);
    const kind = bytes.readUInt32LE(offset + 38) >>> 28;
    check((kind === 0 || kind === 4 || kind === 8) && !(bytes.readUInt16LE(offset + 8) & 1) &&
          [0, 8].includes(method), 'Unsupported NuGet ZIP entry: ' + name);
    total += size;
    check(total <= 256 * 1024 * 1024, 'Unpacked package exceeds limit');
    offset += 46 + nameLength + bytes.readUInt16LE(offset + 30) + bytes.readUInt16LE(offset + 32);
    const key = name.normalize('NFC').toLowerCase();
    const parts = key.replace(/\/$/, '').split('/');
    check(!seen.has(key) && parts.every(part => part && !/[\\:\x00-\x1f\uFFFD]|[. ]$/.test(part)
      && !/^(con|aux|nul|prn|com\d|lpt\d)(\.|$)/.test(part)), 'Unsafe or duplicate ZIP path: ' + name);
    seen.add(key);
    if (name.endsWith('/')) continue;
    const start = header + 30 + nameLength + bytes.readUInt16LE(header + 28);
    check(bytes.readUInt32LE(header) === 0x04034b50 && bytes.readUInt16LE(header + 26) === nameLength &&
          bytes.toString('utf8', header + 30, header + 30 + nameLength) === name && start + compressed <= directory,
          'Inconsistent ZIP header: ' + name);
    if (key === '.signature.p7s') signed = size > 0;
    if (id.startsWith('SubtitleExtractslator.Cli.') && key.startsWith('tools/')) {
      check(name === prefix + executable || name === prefix + 'runtime.json', 'Unexpected Rust subtitle payload: ' + name);
    }
    if (!key.endsWith('.nuspec') && !name.startsWith(prefix)) continue;
    const raw = bytes.subarray(start, start + compressed);
    const data = method === 8 ? inflateRawSync(raw, { maxOutputLength: size || 1 }) : raw;
    check(data.length === size, 'Incorrect ZIP entry size: ' + name);
    if (key.endsWith('.nuspec')) {
      check(!nuspec && key === id.toLowerCase() + '.nuspec', 'Incorrect NuGet manifest filename');
      nuspec = data.toString('utf8');
    } else {
      files.set(name.slice(prefix.length), data);
    }
  }
  check(offset === end && signed, 'Invalid or unsigned NuGet package');
  const identity = nuspec?.match(/<metadata>\s*<id>([^<]+)<\/id>\s*<version>([^<]+)<\/version>/);
  check(identity && identity[1].toLowerCase() === id.toLowerCase() && identity[2] === version,
        'NuGet manifest ID/version mismatch');
  check(files.get(executable)?.length, 'Missing apphost for ' + rid + ': ' + executable);
  if (id.startsWith('Techne.Loom.')) {
    const runtime = JSON.parse(files.get('runtime.json')?.toString('utf8') ?? '{}');
    check(runtime.implementation === 'rust' && runtime.package_id === id && runtime.version === version
          && runtime.rid === rid && runtime.entrypoint === executable, 'Incorrect Loom Rust runtime identity');
    check(files.get('docs/en/' + runtime.guide_path)?.length, 'Missing Loom runtime guide');
  } else {
    // NativeAOT releases used the same package ID and executable name. Require
    // the Rust packer's identity and digest on both cache hits and downloads.
    const manifest = JSON.parse(files.get('runtime.json')?.toString('utf8') ?? '{}');
    const digest = createHash('sha512').update(files.get(executable)).digest('base64');
    check(manifest.implementation === 'rust' && manifest.package_id === id && manifest.rid === rid &&
          manifest.version === version && manifest.entrypoint === executable && manifest.sha512 === digest,
          'Expected a verified Rust subtitle CLI package. Install the skill for a published Rust version.');
  }
  return files;
}

module.exports = { FLAT, PACKAGE_LIMIT, check, metadata, verifiedPackage, packageFiles };
