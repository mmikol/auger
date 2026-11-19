// HTTP client for the Auger API (SPEC section 4). Paths are written in full: '/api/cases/c_ab12cd34/state'.
//
//   api.get(path, opts)  api.post(path, body, opts)  api.patch  api.put  api.del(path, opts)
//       opts = {query, signal, lane, headers, keepalive}. query values that are objects are sent as JSON
//       (sort, filter); blank ones are left out. lane ('grid', 'profile', 'preview', 'join', 'explore') is
//       sent as X-Lane: a newer request on a lane makes the server drop the older one, which then rejects
//       with an AbortError here. Resolves with the parsed JSON object.
//       A read on a lane that ANOTHER window's read replaced is asked again (twice at most, after a short
//       pause; if it is replaced every time it rejects with an ApiError, code 'replaced', in plain words);
//       a read on any path told that the case's working copy was damaged and thrown away (503,
//       code 'damaged') is asked again once, since the same request then works.
//   api.upload(path, files, onProgress, {field = 'files', headers})   multipart; onProgress(0..1)
//   api.download(path, {query, body, filename})              GET streams to disk; with a body it POSTs first
//   api.latest(key, (signal) => promise)    one call per key at a time: starting a new one aborts the previous
//       one, and a superseded call rejects with an AbortError (test with isAbort) even if its answer arrives.
//   api.onContact(fn(ok)) -> off            told after every request whether the server answered at all
//   api.setTransport(fn | null)             swap fetch for a stand-in (demo pages); null restores fetch
//   casePath(caseId, rest)                  '/api/cases/<id>' + rest
//
// Every failure is an ApiError {message, hint, code, status, ref, data}. A server that does not answer is
// code 'network' with status 0. Non-GET requests carry the X-Auger header the server insists on.

import { limitSaid } from './limits.js';

export class ApiError extends Error {
  constructor({ message, hint = null, code = 'error', status = 0, ref = null, data = null }) {
    super(message);
    this.name = 'ApiError';
    Object.assign(this, { hint, code, status, ref, data });
  }
}

export const isAbort = (err) => !!err && err.name === 'AbortError';
export const casePath = (caseId, rest = '') => `/api/cases/${encodeURIComponent(caseId)}${rest}`;

const FALLBACK = {
  403: 'Refused.',
  404: 'Not found.',
  409: 'Conflict in this EDA.',
  get 413() { return `That file is larger than ${limitSaid('MAX_UPLOAD_MB', 'MB')}.`; },
};

let transport = null;
const contactListeners = new Set();
const latestCalls = new Map();
const laneTurns = new Map(); // 'case lane' -> how many requests this window has sent on that lane
const REPLACED_TRIES = 2;

const send = (url, init) => (transport || fetch)(url, init);
const reportContact = (ok) => contactListeners.forEach((fn) => fn(ok));
const abortError = () => new DOMException('Superseded by a newer request.', 'AbortError');
const lostContact = () => new ApiError({
  message: 'Lost contact with the app.',
  hint: 'Nothing changed.',
  code: 'network',
});

/** Append a query object to a path; objects become JSON, blanks are skipped. */
export function withQuery(path, query) {
  if (!query) return path;
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(query)) {
    if (value === undefined || value === null || value === '') continue;
    params.set(key, typeof value === 'object' ? JSON.stringify(value) : String(value));
  }
  const text = params.toString();
  return text ? `${path}${path.includes('?') ? '&' : '?'}${text}` : path;
}

const pause = (ms) => new Promise((resolve) => { setTimeout(resolve, ms); });
const laneKey = (path, lane) => `${(/^\/api\/cases\/([^/?]+)/.exec(path) || [])[1] || ''} ${lane}`;

/** Send a request and read its answer, asking again where the server says that asking again works. */
async function ask(method, path, opts = {}) {
  const { lane, signal } = opts;
  const key = lane ? laneKey(path, lane) : null;
  const turn = key ? (laneTurns.get(key) || 0) + 1 : 0;
  if (key) laneTurns.set(key, turn);
  // Dropped for good: stopped by the caller, or replaced by a newer request of this window on the lane.
  const dropped = () => (signal && signal.aborted) || !key || laneTurns.get(key) !== turn;
  let replaced = 0;
  let rebuilt = false;
  for (;;) {
    const res = await request(method, path, opts);
    if (res.status === 499) {
      if (dropped()) throw abortError();
      if (replaced === REPLACED_TRIES) {
        throw new ApiError({
          message: 'Another window read this EDA at the same time.',
          hint: 'Nothing changed. Try again.',
          code: 'replaced', status: 499,
        });
      }
      replaced += 1;
      // Two windows that keep replacing each other must not ask again in step: the pause is uneven.
      await pause(120 * replaced + Math.random() * 200);
      if (dropped()) throw abortError();
      continue;
    }
    try {
      return await parse(res);
    } catch (err) {
      const read = method === 'GET' || !!lane;
      if (!read || rebuilt || !(err instanceof ApiError) || err.code !== 'damaged') throw err;
      rebuilt = true;
    }
  }
}

async function parse(res) {
  if (res.status === 499) throw abortError();
  const isJson = (res.headers.get('content-type') || '').includes('json');
  // A request stopped while its answer was still arriving is stopped, not answered with nothing.
  const data = isJson ? await res.json().catch((err) => { if (isAbort(err)) throw err; return null; }) : null;
  if (res.ok) return data ?? {};
  const err = (data && data.error) || {};
  throw new ApiError({
    message: err.message || FALLBACK[res.status]
      || (res.status >= 500 ? 'Server error. Your work is safe.' : 'That did not work.'),
    hint: err.hint || null,
    code: err.code || `http_${res.status}`,
    status: res.status,
    ref: err.ref || null,
    data,
  });
}

async function request(method, path, { body, query, signal, keepalive, lane, headers } = {}) {
  const init = { method, signal, keepalive, headers: { Accept: 'application/json', ...headers } };
  if (method !== 'GET') init.headers['X-Auger'] = '1';
  if (lane) init.headers['X-Lane'] = lane;
  if (typeof FormData !== 'undefined' && body instanceof FormData) init.body = body;
  else if (body !== undefined) {
    init.headers['Content-Type'] = 'application/json';
    init.body = JSON.stringify(body);
  }
  let res;
  try {
    res = await send(withQuery(path, query), init);
  } catch (err) {
    if (isAbort(err)) throw err;
    reportContact(false);
    throw lostContact();
  }
  reportContact(true);
  return res;
}

const json = (method) => (path, body, opts) => ask(method, path, { ...opts, body });

function upload(path, files, onProgress, { field = 'files', signal, headers = {} } = {}) {
  const form = new FormData();
  for (const file of files) form.append(field, file, file.name);
  if (transport) return request('POST', path, { body: form, signal, headers }).then(parse);
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open('POST', path);
    const sent = { ...headers, 'X-Auger': '1', Accept: 'application/json' };
    for (const [name, value] of Object.entries(sent)) xhr.setRequestHeader(name, value);
    xhr.upload.onprogress = (e) => { if (e.lengthComputable && onProgress) onProgress(e.loaded / e.total); };
    xhr.onload = () => {
      reportContact(true);
      const headers = { 'content-type': xhr.getResponseHeader('content-type') || '' };
      parse(new Response(xhr.responseText || null, { status: xhr.status, headers })).then(resolve, reject);
    };
    xhr.onerror = () => { reportContact(false); reject(lostContact()); };
    xhr.onabort = () => reject(abortError());
    if (signal) signal.addEventListener('abort', () => xhr.abort(), { once: true });
    xhr.send(form);
  });
}

function saveAs(href, filename) {
  const a = document.createElement('a');
  a.href = href;
  a.download = filename || '';
  document.body.append(a);
  a.click();
  a.remove();
}

async function download(path, { query, body, filename } = {}) {
  if (body === undefined) { saveAs(withQuery(path, query), filename); return; }
  const res = await request('POST', path, { query, body });
  if (!res.ok) await parse(res);
  const named = /filename="?([^";]+)"?/.exec(res.headers.get('content-disposition') || '');
  const url = URL.createObjectURL(await res.blob());
  saveAs(url, filename || (named && named[1]) || 'download');
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
}

function latest(key, fn) {
  const previous = latestCalls.get(key);
  if (previous) previous.abort();
  const ctrl = new AbortController();
  latestCalls.set(key, ctrl);
  const settle = (isCurrent) => { if (isCurrent) latestCalls.delete(key); };
  return Promise.resolve().then(() => fn(ctrl.signal)).then(
    (value) => {
      const isCurrent = latestCalls.get(key) === ctrl;
      settle(isCurrent);
      if (!isCurrent) throw abortError();
      return value;
    },
    (err) => { settle(latestCalls.get(key) === ctrl); throw err; },
  );
}

export const api = {
  get: (path, opts) => ask('GET', path, opts),
  post: json('POST'),
  patch: json('PATCH'),
  put: json('PUT'),
  del: (path, opts) => ask('DELETE', path, opts),
  upload,
  download,
  latest,
  onContact(fn) { contactListeners.add(fn); return () => contactListeners.delete(fn); },
  setTransport(fn) { transport = fn || null; },
};
