// Thin typed fetch layer over the shell API. Errors are application/problem+json → ApiError(code).
export class ApiError extends Error {
  constructor(public status: number, public code: string, message: string, public detail?: string, public body?: any) {
    super(message)
  }
}

export async function api<T = any>(path: string, init: RequestInit & { json?: unknown } = {}): Promise<T> {
  const { json, headers, ...rest } = init
  const res = await fetch(path, {
    ...rest,
    headers: { ...(json !== undefined ? { 'Content-Type': 'application/json' } : {}), ...(headers || {}) },
    body: json !== undefined ? JSON.stringify(json) : rest.body,
    credentials: 'same-origin',
  })
  const text = await res.text()
  const body = text ? safeJson(text) : null
  if (!res.ok) {
    throw new ApiError(res.status, body?.code || `HTTP_${res.status}`, body?.title || res.statusText, body?.detail, body)
  }
  return body as T
}

function safeJson(t: string) {
  try {
    return JSON.parse(t)
  } catch {
    return { raw: t }
  }
}

export function idemKey(prefix: string, id: string) {
  return `${prefix}-${id}`.replace(/[^a-zA-Z0-9-]/g, '').slice(0, 80)
}

/** POST that streams server-sent events (fetch + ReadableStream; EventSource cannot POST). */
export async function postSSE(path: string, json: unknown, onEvent: (event: string, data: any) => void,
                              signal?: AbortSignal): Promise<void> {
  const res = await fetch(path, {
    method: 'POST', headers: { 'Content-Type': 'application/json', Accept: 'text/event-stream' },
    body: JSON.stringify(json), signal, credentials: 'same-origin',
  })
  if (!res.ok || !res.body) {
    const body = safeJson(await res.text())
    throw new ApiError(res.status, body?.code || `HTTP_${res.status}`, body?.title || res.statusText, body?.detail)
  }
  const reader = res.body.getReader()
  const dec = new TextDecoder()
  let buf = ''
  for (;;) {
    const { value, done } = await reader.read()
    if (done) break
    buf += dec.decode(value, { stream: true })
    let i: number
    while ((i = buf.indexOf('\n\n')) >= 0) {
      const block = buf.slice(0, i)
      buf = buf.slice(i + 2)
      const ev = parseBlock(block)
      if (ev) onEvent(ev.event, ev.data)
    }
  }
  const tail = parseBlock(buf)
  if (tail) onEvent(tail.event, tail.data)
}

export function parseBlock(block: string): { event: string; data: any } | null {
  let event = 'message'
  const data: string[] = []
  for (const line of block.split('\n')) {
    if (line.startsWith('event:')) event = line.slice(6).trim()
    else if (line.startsWith('data:')) data.push(line.slice(5).trimStart())
  }
  if (!data.length) return null
  return { event, data: safeJson(data.join('\n')) }
}
