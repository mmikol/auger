// What the Data view's reads get from the shell's api.js when a request is stopped or the server is gone
// (found while exercising the Data view: a read stopped while its answer was arriving came back as {} and was
// then remembered under its key, so the view crashed on the next use of it).
// Run: .venv/lib/python3.12/site-packages/playwright/driver/node --test tests/verification/js/data-contact.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import { api, isAbort } from '../../../app/static/js/api.js';

const answer = (json, status = 200) => ({ ok: status < 400, status, headers: { get: () => 'application/json' }, json });

test('a read stopped while its answer is arriving is stopped, not answered with an empty object', async () => {
  api.setTransport(async () => answer(async () => { throw new DOMException('The user aborted a request.', 'AbortError'); }));
  try {
    await assert.rejects(api.get('/api/cases/c1/join/suggestions'), (err) => isAbort(err));
  } finally {
    api.setTransport(null);
  }
});

test('an answer that arrives whole is passed on as it is; an empty one is {}', async () => {
  api.setTransport(async () => answer(async () => ({ edges: [], pending: 0 })));
  try {
    assert.deepEqual(await api.get('/api/cases/c1/join/suggestions'), { edges: [], pending: 0 });
    api.setTransport(async () => answer(async () => null));
    assert.deepEqual(await api.get('/api/x'), {});
  } finally {
    api.setTransport(null);
  }
});

test('a server that does not answer is "lost contact", and every listener is told', async () => {
  const told = [];
  const off = api.onContact((ok) => told.push(ok));
  api.setTransport(async () => { throw new TypeError('Failed to fetch'); });
  try {
    await assert.rejects(api.get('/api/health'), (err) => err.code === 'network' && /Lost contact/.test(err.message));
    assert.deepEqual(told, [false]);
  } finally {
    api.setTransport(null);
    off();
  }
});

test('a change the server refuses because the case moved on is code "stale"', async () => {
  api.setTransport(async () => answer(async () => ({ error: { message: 'This case was changed elsewhere.', code: 'stale' } }), 409));
  try {
    await assert.rejects(api.post('/api/cases/c1/nodes', {}), (err) => err.code === 'stale' && err.status === 409);
  } finally {
    api.setTransport(null);
  }
});
