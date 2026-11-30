#!/usr/bin/env node
// Raise the npm packages of security-overrides.json in upstream's package.json.
//
//     package-overrides.js PACKAGE_JSON OVERRIDES_JSON
//
// A package upstream names directly gets the fixed version in its own entry
// and an override that refers to it ("$name"), so the transitive copies follow;
// every other package gets an override. A package whose direct entry already
// asks for the fixed version or a later one stays as upstream wrote it.
'use strict';
const fs = require('fs');

const SECTIONS = ['dependencies', 'devDependencies'];

// the version numbers at the start of a range or a version: "^2.5.27" -> [2, 5, 27]
function lowest(spec) {
  const found = /(\d+)(?:\.(\d+))?(?:\.(\d+))?/.exec(spec);
  return found ? found.slice(1).map((part) => Number(part || 0)) : null;
}

function atLeast(spec, fixed) {
  const have = lowest(spec);
  const need = lowest(fixed);
  if (!have || !need) return false;
  for (let i = 0; i < 3; i++) {
    if (have[i] !== need[i]) return have[i] > need[i];
  }
  return true;
}

function apply(pkg, overrides) {
  const changed = [];
  pkg.overrides = pkg.overrides || {};
  for (const [name, fixed] of Object.entries(overrides)) {
    const sections = SECTIONS.filter((section) => pkg[section] && pkg[section][name]);
    if (sections.length === 0) {
      pkg.overrides[name] = fixed;
      changed.push(`${name} ${fixed}`);
      continue;
    }
    const range = /^\d|^[\^~>=]/.test(fixed);
    if (range && sections.every((section) => atLeast(pkg[section][name], fixed))) continue;
    for (const section of sections) pkg[section][name] = fixed;
    // npm takes no address as an override; such a package is a direct one only
    if (range) pkg.overrides[name] = `$${name}`;
    changed.push(`${name} ${fixed}`);
  }
  return changed;
}

if (require.main === module) {
  const [packageJson, overridesJson] = process.argv.slice(2);
  if (!packageJson || !overridesJson) {
    console.error('usage: package-overrides.js PACKAGE_JSON OVERRIDES_JSON');
    process.exit(2);
  }
  const pkg = JSON.parse(fs.readFileSync(packageJson, 'utf8'));
  const changed = apply(pkg, JSON.parse(fs.readFileSync(overridesJson, 'utf8')));
  fs.writeFileSync(packageJson, JSON.stringify(pkg, null, '\t') + '\n');
  console.log(`package-overrides: ${changed.length} packages raised: ${changed.join(', ')}`);
}

module.exports = { apply, atLeast };
