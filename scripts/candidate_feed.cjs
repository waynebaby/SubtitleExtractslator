// Test-only preload. Serve the exact local candidate and pass Loom through to NuGet.
const fs = require('node:fs');
const { createHash } = require('node:crypto');
const { id, version } = JSON.parse(fs.readFileSync('feed.json'));
const bytes = fs.readFileSync('candidate.nupkg');
const key = id.toLowerCase();
const origin = 'https://api.nuget.org/';
const catalogEntry = origin + 'v3/catalog0/data/candidate.json';
const network = global.fetch;
global.fetch = (url, options) => {
  if (url === origin + `v3-flatcontainer/${key}/${version}/${key}.${version}.nupkg`) return new Response(bytes);
  if (url === origin + `v3/registration5-gz-semver2/${key}/${version}.json`) {
    return Response.json({ listed: true, catalogEntry });
  }
  if (url === catalogEntry) return Response.json({
    id, version, listed: true, packageHashAlgorithm: 'SHA512', packageSize: bytes.length,
    packageHash: createHash('sha512').update(bytes).digest('base64'),
  });
  if (url.includes('subtitleextractslator')) throw Error('Unexpected CLI request: ' + url);
  return network(url, options);
};
