import { ApiError } from './client'

// code → user-facing sentence (harness spec 5.6)
const MESSAGES: Record<string, string> = {
  USER_TOKEN_REQUIRED: '사용자 권한 대행이 꺼져 있어 대화할 수 없습니다 — 관리자에게 문의하세요',
  AGENT_ACCESS_DENIED: '이 에이전트를 쓸 권한이 없습니다',
  ACCESS_REQUIRED: '권한이 없습니다',
  AGENT_NOT_PLACED: '아직 게시되지 않았거나 배치 중입니다 — 30초 뒤 다시 시도하세요',
  RUNTIME_UNAUTHORIZED: '실행 서버 응답에 문제가 있습니다',
  RUNTIME_ERROR: '실행 서버 응답에 문제가 있습니다',
  SPEC_INVALID: '검증을 통과하지 못했습니다',
  IMMUTABLE_FIELDS: '이름 · 과제는 바꿀 수 없습니다',
  AGENT_EXISTS: '같은 이름의 에이전트가 이미 있습니다',
  PROJECT_EXISTS: '같은 키의 과제가 이미 있습니다',
  NO_VERSION: '먼저 버전을 확정하세요',
  JOB_SUBMIT_FAILED: '작업을 시작하지 못했습니다 — 다시 시도하세요',
  TRACE_READER_OFF: '트레이스를 읽지 못했습니다',
  TRACE_READ_FAILED: '트레이스를 읽지 못했습니다',
  TRACE_NOT_READY: '기록 중입니다 (보통 수 초)',
  PROJECT_NOT_ACTIVE: '과제가 아직 준비되지 않았습니다 (승인 · 프로비저닝 중)',
  INVALID_KEY: '과제 키 형식이 올바르지 않습니다 — 소문자로 시작, 소문자 · 숫자 · 하이픈 3~32자',
  INVALID_NAME: '이름 형식이 올바르지 않습니다 — 소문자 · 숫자 · 하이픈 3~48자',
}

const TECHNICAL = /scope|reqid|oauth|token|http_?\d|traceback|exception|errorcode|[a-z]+\.[a-z_]+\.[a-z_]+/i

/** People-readable sentence only (spec 5.0): raw provider text · request ids go to "자세히" (errorDetail). */
export function errorText(e: unknown): string {
  if (e instanceof ApiError) {
    if (MESSAGES[e.code]) return MESSAGES[e.code]
    if (e.status === 403) return '권한이 없어 이 작업을 할 수 없습니다 — 오너나 관리자에게 요청하세요'
    return e.message && !TECHNICAL.test(e.message) ? e.message : '요청을 처리하지 못했습니다 — 잠시 뒤 다시 시도하세요'
  }
  const m = e instanceof Error ? e.message : String(e)
  return TECHNICAL.test(m) ? '요청을 처리하지 못했습니다 — 잠시 뒤 다시 시도하세요' : m
}
export function errorDetail(e: unknown): string | undefined {
  if (e instanceof ApiError) return [e.message, e.detail].filter(Boolean).join(' — ') || undefined
  return e instanceof Error ? e.message : undefined
}
export function errorCode(e: unknown): string | undefined {
  return e instanceof ApiError ? e.code : undefined
}
