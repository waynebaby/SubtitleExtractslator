'use strict';

// CI only. Public NuGet signing changes the archive but must preserve the executable.
const { execFileSync } = require('node:child_process');
const http = require('node:http');
const path = require('node:path');
const { check, verifiedPackage, packageFiles } =
  require('../.github/skills/subtitle-extractslator/assets/bootstrap/nuget.cjs');
const runtime = require('../release-set.json').packages.runtime;

async function verifyRid(rid, version, directory, deadline) {
  const id = 'SubtitleExtractslator.Cli.' + rid;
  const exe = 'SubtitleExtractslator.Cli' + (rid.startsWith('win-') ? '.exe' : '');
  const bytes = await verifiedPackage(id, version, null, null, deadline);
  const files = packageFiles(bytes, id, version, rid, exe);
  const candidate = path.resolve(directory, id + '.' + version + '.nupkg');
  const original = execFileSync('unzip', ['-p', candidate, 'tools/' + rid + '/' + exe],
                                { maxBuffer: 256 * 1024 * 1024 });
  check(files.get(exe).equals(original), 'Public executable differs from candidate: ' + id);
  console.log('Verified public package', id, version);
}

async function verify(version, directory) {
  check(/^\d+\.\d+\.\d+(-beta)?$/.test(version) && directory, 'Provide an exact package version and candidate directory');
  const rids = runtime.rids;
  check(rids.length === 8 && new Set(rids).size === 8, 'Expected eight distinct RIDs');
  const pending = rids.values();
  const deadline = Date.now() + 60 * 60 * 1000;
  async function worker() {
    for (let item = pending.next(); !item.done; item = pending.next()) {
      await verifyRid(item.value, version, directory, deadline);
    }
  }
  // Report each failing worker, even when several downloads fail together.
  const results = await Promise.allSettled(Array.from({length: 4}, worker));
  const failures = results.filter(result => result.status === 'rejected');
  if (failures.length) throw new Error(failures.map(result => result.reason.message).join('\n'));
}

if (require.main === module) {
  http.setGlobalProxyFromEnv?.();
  verify(process.argv[2], process.argv[3]).catch(error => {
    console.error(error.message);
    process.exitCode = 1;
  });
}

module.exports = { verifyRid, verify };
