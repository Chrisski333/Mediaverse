// Access to the local Python backend.
//
// The backend runs an HTTP server on 127.0.0.1 with a random port and access token,
// both handed over by the main process (window.native.backendInfo). Requests carry
// the token in the X-Token header; URLs used by <img>/<video>/<audio> and the
// EventSource carry it as query parameter because those cannot send headers.

let base = '';               // "http://127.0.0.1:<port>"
let token = '';
const listeners = new Map(); // event name → Set of callbacks ('*' receives all events)

// Fetches port and token from the main process and opens the event stream.
export async function connect() {
  const info = await window.native.backendInfo();
  base = `http://127.0.0.1:${info.port}`;
  token = info.token;
  openEvents();
}

// Server-sent events of the backend: {"event": name, "data": …}
function openEvents() {
  const es = new EventSource(`${base}/api/events?token=${encodeURIComponent(token)}`);
  es.onmessage = (msg) => {
    let parsed;
    try { parsed = JSON.parse(msg.data); } catch (_) { return; }
    for (const cb of listeners.get(parsed.event) || []) cb(parsed.data);
    for (const cb of listeners.get('*') || []) cb(parsed.event, parsed.data);
  };
  es.onerror = () => { /* EventSource reconnects by itself */ };
}

// Subscribes to a backend event; returns a function that unsubscribes again.
export function on(event, cb) {
  if (!listeners.has(event)) listeners.set(event, new Set());
  listeners.get(event).add(cb);
  return () => listeners.get(event).delete(cb);
}

// Error answer of the backend; `message` is the (German) text for the user.
export class ApiError extends Error {
  constructor(message, status) { super(message); this.status = status; }
}

// JSON request; throws ApiError for non-2xx answers.
async function request(method, path, body) {
  const resp = await fetch(base + path, {
    method,
    headers: { 'X-Token': token, ...(body !== undefined ? { 'Content-Type': 'application/json' } : {}) },
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });
  let data = null;
  try { data = await resp.json(); } catch (_) { /* empty body */ }
  if (!resp.ok) throw new ApiError((data && data.error) || `HTTP ${resp.status}`, resp.status);
  return data;
}

// GET with query parameters (null/empty values are left out)
export const get = (path, params) => {
  const qs = params ? `?${new URLSearchParams(Object.entries(params).filter(([, v]) => v != null && v !== ''))}` : '';
  return request('GET', path + qs);
};
export const post = (path, body = {}) => request('POST', path, body);

// URL of a local file for <img>/<video>, which cannot send their own headers.
// Remote and in-memory URLs are returned unchanged.
export function mediaUrl(path) {
  if (!path) return '';
  if (/^(https?|data|blob):/.test(path)) return path;
  return `${base}/media?path=${encodeURIComponent(path)}&token=${encodeURIComponent(token)}`;
}

// URL of the preview image of a video file
export function thumbUrl(path, duration) {
  return `${base}/api/thumb?path=${encodeURIComponent(path)}&duration=${duration || ''}&token=${encodeURIComponent(token)}`;
}

// URL of a live transcoding registered with POST /api/video/session
export function streamUrl(sessionId) {
  return `${base}/video/stream/${sessionId}?token=${encodeURIComponent(token)}`;
}
