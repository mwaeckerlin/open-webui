// bin/package-overrides.js: the npm packages of security-overrides.json in
// upstream's package.json
'use strict';
const assert = require('node:assert/strict');
const path = require('node:path');
const { test } = require('node:test');

const { apply, atLeast } = require(path.join(__dirname, '..', '..', 'bin', 'package-overrides.js'));

// entries of package.json of Open WebUI v0.13.5
function upstream() {
  return {
    dependencies: { i18next: '^23.10.0', katex: '^0.16.22', mermaid: '^11.17.2', xlsx: '^0.18.5' },
    devDependencies: { '@sveltejs/kit': '^2.5.27', vite: '^5.4.21' },
  };
}

test('a direct package gets the fixed version and an override that refers to it', () => {
  const pkg = upstream();
  const changed = apply(pkg, { katex: '^0.18.2', '@sveltejs/kit': '^3.1.1' });
  assert.equal(pkg.dependencies.katex, '^0.18.2');
  assert.equal(pkg.devDependencies['@sveltejs/kit'], '^3.1.1');
  assert.deepEqual(pkg.overrides, { katex: '$katex', '@sveltejs/kit': '$@sveltejs/kit' });
  assert.deepEqual(changed, ['katex ^0.18.2', '@sveltejs/kit ^3.1.1']);
});

test('a transitive package gets an override', () => {
  const pkg = upstream();
  apply(pkg, { cookie: '^0.7.0' });
  assert.deepEqual(pkg.overrides, { cookie: '^0.7.0' });
  assert.equal(pkg.dependencies.cookie, undefined);
});

test('a direct package upstream already raised stays as upstream wrote it', () => {
  const pkg = upstream();
  pkg.dependencies.i18next = '^27.0.0';
  const changed = apply(pkg, { i18next: '^26.3.4' });
  assert.equal(pkg.dependencies.i18next, '^27.0.0');
  assert.deepEqual(pkg.overrides, {});
  assert.deepEqual(changed, []);
});

test('a package from an address replaces the direct entry without an override', () => {
  const pkg = upstream();
  apply(pkg, { xlsx: 'https://cdn.sheetjs.com/xlsx-latest/xlsx-latest.tgz' });
  assert.equal(pkg.dependencies.xlsx, 'https://cdn.sheetjs.com/xlsx-latest/xlsx-latest.tgz');
  assert.deepEqual(pkg.overrides, {});
});

test('versions compare by number', () => {
  assert.equal(atLeast('^0.16.22', '^0.18.2'), false);
  assert.equal(atLeast('^0.18.10', '^0.18.2'), true);
  assert.equal(atLeast('~26.3.4', '^26.3.4'), true);
  assert.equal(atLeast('^2.70.4', '^3.1.1'), false);
});
