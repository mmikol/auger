// useQuery: read-only server data for a component (SPEC 11.4).
//
//   const {data, error, loading, stale, refetch, cancel} = useQuery(key, (signal) => promise, {keep = true})
//
//   key      a string or anything JSON can print; null / false / undefined means "nothing to fetch".
//            Put the node's hash (or state.rev) in the key: a key is fetched once and then served from memory,
//            so a change must change the key. The last 100 answers are kept.
//   data     the answer for this key, or (keep) the previous key's answer while the new one loads, in which
//            case stale is true and the caller dims it. undefined when there is nothing to show.
//   loading  a request for this key is on the way.        error    the ApiError of the last attempt, or null
//   refetch  forget this key's answer and ask again.      cancel   stop waiting ("Still working... Cancel")
//
// A superseded request is aborted and its late answer ignored. Components asking for the same key at the
// same time share one request, which is aborted only when the last of them stops waiting.
// clearQueries() empties the memory (the shell does it when the case changes).
// prefetchQuery(key, fetcher) -> cancel()   asks for a key before a component needs it (hovering a bar).

import { useEffect, useRef, useState } from './lib.js';
import { isAbort } from './api.js';

const LIMIT = 100;
const cache = new Map();
const inflight = new Map();

function remember(key, data) {
  cache.delete(key);
  cache.set(key, data);
  if (cache.size > LIMIT) cache.delete(cache.keys().next().value);
}

function recall(key) {
  const data = cache.get(key);
  cache.delete(key);
  cache.set(key, data);
  return data;
}

/** Join (or start) the request for a key. release() gives up the caller's interest in it. */
function join(key, fetcher) {
  let entry = inflight.get(key);
  if (!entry) {
    const ctrl = new AbortController();
    entry = { ctrl, waiting: 0, promise: null };
    entry.promise = Promise.resolve()
      .then(() => fetcher(ctrl.signal))
      .then((data) => { remember(key, data); return data; })
      .finally(() => { if (inflight.get(key) === entry) inflight.delete(key); });
    inflight.set(key, entry);
  }
  entry.waiting += 1;
  let released = false;
  const release = () => {
    if (released) return;
    released = true;
    entry.waiting -= 1;
    if (entry.waiting === 0 && inflight.get(key) === entry) {
      inflight.delete(key);
      entry.ctrl.abort();
    }
  };
  return { promise: entry.promise, release };
}

export function clearQueries() {
  cache.clear();
}

/** Fetch a key ahead of need (a hover): a useQuery for it then finds the answer or joins the request. Returns cancel(). */
export function prefetchQuery(key, fetcher) {
  const k = keyText(key);
  if (k === null || cache.has(k) || inflight.has(k)) return () => {};
  const { promise, release } = join(k, fetcher);
  promise.then(release, release);
  return release;
}

const keyText = (key) => (key === null || key === undefined || key === false ? null : typeof key === 'string' ? key : JSON.stringify(key));

export function useQuery(key, fetcher, { keep = true } = {}) {
  const k = keyText(key);
  const fetcherRef = useRef(fetcher);
  fetcherRef.current = fetcher;
  const releaseRef = useRef(null);
  const [attempt, setAttempt] = useState(0);
  // key: the key `loading` and `error` describe; dataKey: the key `data` belongs to.
  const [state, setState] = useState({ key: null, dataKey: null, data: undefined, error: null, loading: false });

  useEffect(() => {
    if (k === null) return undefined;
    if (cache.has(k)) {
      setState({ key: k, dataKey: k, data: recall(k), error: null, loading: false });
      return undefined;
    }
    let live = true;
    setState((s) => ({ ...s, key: k, error: null, loading: true, data: keep ? s.data : undefined }));
    const ask = fetcherRef.current;   // this key's fetcher: join calls it a moment later, when a newer render may have swapped the ref
    const { promise, release } = join(k, (signal) => ask(signal));
    releaseRef.current = release;
    promise.then(
      (data) => { if (live) setState({ key: k, dataKey: k, data, error: null, loading: false }); },
      (error) => { if (live && !isAbort(error)) setState((s) => ({ ...s, key: k, error, loading: false })); },
    );
    return () => { live = false; release(); };
  }, [k, attempt]);

  const refetch = () => { if (k !== null) { cache.delete(k); setAttempt((n) => n + 1); } };
  const cancel = () => {
    if (releaseRef.current) releaseRef.current();
    setState((s) => (s.loading ? { ...s, loading: false } : s));
  };

  if (k === null) return { data: undefined, error: null, loading: false, stale: false, refetch, cancel };
  if (state.key !== k) {
    // The key changed in this render; the effect has not caught up yet.
    if (cache.has(k)) return { data: cache.get(k), error: null, loading: false, stale: false, refetch, cancel };
    const data = keep ? state.data : undefined;
    return { data, error: null, loading: true, stale: data !== undefined, refetch, cancel };
  }
  const stale = state.data !== undefined && state.dataKey !== k;
  return { data: state.data, error: state.error, loading: state.loading, stale, refetch, cancel };
}
