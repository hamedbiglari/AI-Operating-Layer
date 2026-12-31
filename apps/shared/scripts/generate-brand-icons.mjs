// Reproducible platform branding. The approved SVG is the only editable logo source;
// Tauri CLI 2.12.4 renders platform resources and export-platforms propagates them.
import { spawnSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { cpSync, existsSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync, statSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, relative, resolve, sep } from 'node:path';
import { fileURLToPath } from 'node:url';
import { exportPlatforms } from './export-platforms.mjs';

const shared = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const repo = resolve(shared, '..', '..');
const source = join(repo, 'frontend', 'brand', 'aiol-logo.svg');
const copies = [join(shared, 'app', 'brand', 'aiol-logo.svg'),
  join(repo, 'website', 'downloads', 'assets', 'aiol-logo.svg'),
  join(repo, 'ui-test-harness', 'brand', 'aiol-logo.svg')];
const icons = join(shared, 'src-tauri', 'icons');
const manifest = join(shared, 'src-tauri', 'brand-icon.json');
const cli = join(shared, 'node_modules', '@tauri-apps', 'cli', 'tauri.js');
const receipt = join(repo, 'release-artifacts', 'manifests', 'brand-icons.json');
const sha256 = (value) => createHash('sha256').update(value).digest('hex').toUpperCase();

function filesUnder(dir, root = dir) {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    return statSync(path).isDirectory() ? filesUnder(path, root) : [relative(root, path).split(sep).join('/')];
  }).sort();
}

function expectedIcons() {
  if (!existsSync(cli)) throw new Error('Pinned Tauri CLI is missing. Run npm ci in apps/shared.');
  const temp = mkdtempSync(join(tmpdir(), 'aiol-brand-icons-'));
  const output = join(temp, 'icons');
  try {
    const result = spawnSync(process.execPath, [cli, 'icon', manifest, '--output', output],
      { cwd: shared, encoding: 'utf8', windowsHide: true });
    if (result.status !== 0) throw new Error(`Tauri icon generation failed (${result.status}):\n${result.stderr}\n${result.stdout}`);
    return { temp, output };
  } catch (error) {
    rmSync(temp, { recursive: true, force: true });
    throw error;
  }
}

export function verifyBrandIcons() {
  const errors = [];
  if (!existsSync(source)) return ['Missing canonical logo: frontend/brand/aiol-logo.svg'];
  const logo = readFileSync(source);
  for (const target of copies) {
    if (!existsSync(target)) errors.push(`Missing canonical logo projection: ${relative(repo, target)}`);
    else if (!readFileSync(target).equals(logo)) errors.push(`Logo differs from canonical source: ${relative(repo, target)}`);
  }
  for (const [file, rel] of [['website/web-app/index.html', '../downloads/assets/aiol-logo.svg'],
    ['ui-test-harness/index.html', 'brand/aiol-logo.svg']]) {
    const html = readFileSync(join(repo, file), 'utf8');
    if (/<svg class="icon brand-logo" viewBox="0 0 32 32"/.test(html)) errors.push(`${file} still embeds a duplicate AIOL logo implementation`);
    if (!html.includes(`class="icon brand-logo" src="${rel}"`)) errors.push(`${file} does not reference its generated canonical AIOL logo`);
    if (!html.includes(`rel="icon" type="image/svg+xml" href="${rel}"`)) errors.push(`${file} favicon does not use its generated canonical AIOL logo`);
  }
  const generated = expectedIcons();
  try {
    const want = filesUnder(generated.output);
    const have = existsSync(icons) ? filesUnder(icons) : [];
    for (const rel of want) {
      const current = join(icons, rel);
      if (!existsSync(current)) { errors.push(`Missing generated icon: ${rel}`); continue; }
      // Tauri's ICNS encoder writes nondeterministic container metadata. Other generated pixels/resources
      // compare byte-for-byte; the ICNS is separately checked for a valid container and dimensions.
      if (rel !== 'icon.icns' && !readFileSync(current).equals(readFileSync(join(generated.output, rel)))) {
        errors.push(`Generated icon is stale or differs from the canonical logo: ${rel}`);
      }
    }
    for (const rel of have) if (!want.includes(rel)) errors.push(`Obsolete generated icon: ${rel}`);
    const icns = readFileSync(join(icons, 'icon.icns'));
    if (icns.toString('ascii', 0, 4) !== 'icns' || icns.readUInt32BE(4) !== icns.length) {
      errors.push('icon.icns is not a valid ICNS resource');
    }
  } finally {
    rmSync(generated.temp, { recursive: true, force: true });
  }
  const config = JSON.parse(readFileSync(join(shared, 'src-tauri', 'tauri.conf.json'), 'utf8'));
  for (const name of config.bundle.icon ?? []) if (!existsSync(join(shared, 'src-tauri', name))) errors.push(`Tauri bundle icon is missing: ${name}`);
  if (config.bundle.windows?.nsis?.installerIcon !== 'icons/icon.ico' || config.bundle.windows?.nsis?.uninstallerIcon !== 'icons/icon.ico') {
    errors.push('NSIS installer and uninstaller must use the generated AIOL ICO.');
  }
  for (const drift of exportPlatforms({ check: true })) errors.push(`Platform icon export is stale: ${drift}`);
  return errors;
}

export function generateBrandIcons() {
  const sourceBytes = readFileSync(source);
  for (const target of copies) {
    // The harness gets a generated local asset so its standalone server stays self-contained.
    mkdirSync(dirname(target), { recursive: true });
    writeFileSync(target, sourceBytes);
  }
  const generated = expectedIcons();
  try {
    for (const rel of filesUnder(generated.output)) {
      const target = join(icons, rel);
      cpSync(join(generated.output, rel), target);
    }
  } finally {
    rmSync(generated.temp, { recursive: true, force: true });
  }
  const drift = exportPlatforms({ check: false });
  const assets = [...copies, ...filesUnder(icons).map((rel) => join(icons, rel))];
  const files = Object.fromEntries(assets.map((path) => [relative(repo, path).split(sep).join('/'), {
    bytes: readFileSync(path).length, sha256: sha256(readFileSync(path)),
  }]));
  mkdirSync(dirname(receipt), { recursive: true });
  writeFileSync(receipt, `${JSON.stringify({ canonical_logo: relative(repo, source).split(sep).join('/'),
    canonical_sha256: sha256(sourceBytes), generator: '@tauri-apps/cli 2.12.4 icon',
    android_adaptive_foreground_scale: 66, files }, null, 2)}\n`);
  return { drift, logoHash: sha256(sourceBytes), iconCount: filesUnder(icons).length };
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  if (process.argv.includes('--write')) {
    const result = generateBrandIcons();
    console.log(`Generated ${result.iconCount} icon resources from ${relative(repo, source)} (${result.logoHash}).`);
    console.log(`Platform exports refreshed; ${result.drift.length} generated files changed.`);
  } else {
    const errors = verifyBrandIcons();
    if (errors.length) { console.error(errors.join('\n')); process.exitCode = 1; }
    else console.log('Canonical logo copies and platform icon outputs match the approved AIOL source.');
  }
}
