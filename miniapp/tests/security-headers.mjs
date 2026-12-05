import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {basename} from 'node:path';

process.env.VMEDA_STATIC_TEST = '1';
const {locate, securityHeaders} = await import('../server.mjs');
assert.equal(basename(await locate('/profile/subscriptions')), 'index.html');
assert.equal(await locate('/assets/unused.js.map'), null);
assert.equal(await locate('/assets/missing.js'), null);
assert.equal(await locate('/profile/missing.json'), null);
assert.match(securityHeaders['Content-Security-Policy'], /script-src 'self' https:\/\/telegram\.org/);
assert.match(securityHeaders['Content-Security-Policy'], /frame-ancestors[^;]*\*\.telegram\.org/);
const page = await readFile(await locate('/'), 'utf8');
assert.match(page, /<script src="\/theme-init\.js"><\/script>/);
assert.doesNotMatch(page, /<script\s*>/i);
assert.equal(basename(await locate('/theme-init.js')), 'theme-init.js');
