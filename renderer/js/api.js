// Zugriff auf das lokale Python-Backend.

let base = '';
let token = '';
const listeners = new Map();

export async function connect() {
  const info = await window.native.backendInfo();
  base = `http://127.0.0.1:${info.port}`;
  token = info.token;
  openEvents();
}

function openEvents() {
  const es = new EventSource(`${base}/api/events?token=${encodeURIComponent(token)}`);
  es.onmessage = (msg) => {
    let parsed;
    try { parsed = JSON.parse(msg.data); } catch (_) { return; }
    for (const cb of listeners.get(parsed.event) || []) cb(parsed.data);
    for (const cb of listeners.get('*') || []) cb(parsed.event, parsed.data);
  };
  es.onerror = () => { /* EventSource verbindet sich selbst neu */ };
}

export function on(event, cb) {
  if (!listeners.has(event)) listeners.set(event, new Set());
  listeners.get(event).add(cb);
  return () => listeners.get(event).delete(cb);
}

export class ApiError extends Error {
  constructor(message, status) { super(message); this.status = status; }
}

async function request(method, path, body) {
  const resp = await fetch(base + path, {
    method,
    headers: { 'X-Token': token, ...(body !== undefined ? { 'Content-Type': 'application/json' } : {}) },
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });
  let data = null;
  try { data = await resp.json(); } catch (_) { /* leer */ }
  if (!resp.ok) throw new ApiError((data && data.error) || `HTTP ${resp.status}`, resp.status);
  return data;
}

export const get = (path, params) => {
  const qs = params ? `?${new URLSearchParams(Object.entries(params).filter(([, v]) => v != null && v !== ''))}` : '';
  return request('GET', path + qs);
};
export const post = (path, body = {}) => request('POST', path, body);

// URL für <img>/<video>, die keine eigenen Header senden können
export function mediaUrl(path) {
  if (!path) return '';
  if (/^(https?|data|blob):/.test(path)) return path;
  return `${base}/media?path=${encodeURIComponent(path)}&token=${encodeURIComponent(token)}`;
}

export function thumbUrl(path, duration) {
  return `${base}/api/thumb?path=${encodeURIComponent(path)}&duration=${duration || ''}&token=${encodeURIComponent(token)}`;
}

export function streamUrl(sessionId) {
  return `${base}/video/stream/${sessionId}?token=${encodeURIComponent(token)}`;
}
