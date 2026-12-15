import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useMutation, useQuery } from '@tanstack/react-query'
import { api } from '../../api/client'
import { useProject } from '../../shared/store'
import { Field, ProblemAlert } from '../../shared/ui'
import { IDENT_RE, urlOk } from './util'

const STEPS = ['주소', '인증', '확인']

/** External MCP server → project tool (connection + service are created in the platform with the caller's rights). */
export function ExternalMcp() {
  const project = useProject()
  const [step, setStep] = useState(0)
  const [f, setF] = useState({
    name: '', url: '', description: '', risk: 'external', auth: 'bearer',
    bearer_token: '', client_id: '', client_secret: '', token_endpoint: '', oauth_scope: '',
  })
  const set = (p: Partial<typeof f>) => setF({ ...f, ...p })
  const cat = useQuery({ queryKey: ['tools', 'catalog', project.key], queryFn: () => api<any>(`/api/tools/catalog?project=${project.key}`), enabled: !!project.key, staleTime: 5 * 60_000 })
  const reg = useMutation({
    mutationFn: () => api<any>('/api/tools/external-mcp', {
      method: 'POST', json: {
        project_key: project.key, name: f.name, url: f.url, description: f.description, risk: f.risk, auth: f.auth,
        ...(f.auth === 'bearer' ? { bearer_token: f.bearer_token } : { client_id: f.client_id, client_secret: f.client_secret, token_endpoint: f.token_endpoint, oauth_scope: f.oauth_scope }),
      },
    }),
    onSuccess: () => set({ bearer_token: '', client_secret: '' }), // secrets do not stay in the page
  })
  const step0 = IDENT_RE.test(f.name) && urlOk(f.url)
  const step1 = f.auth === 'bearer' ? !!f.bearer_token : !!(f.client_id && f.client_secret && urlOk(f.token_endpoint))
  if (!project.key) return <div className="alert info">위쪽에서 과제를 먼저 고르세요.</div>
  return (
    <>
      <div className="crumb"><Link to="/tools">도구</Link> › 외부 도구 등록</div>
      <h1>외부 도구 등록</h1>
      <p className="lead">사외 · 사내 시스템이 제공하는 MCP 서버를 과제 도구로 등록합니다. 비밀 값은 플랫폼의 연결 저장소에 바로 넘기고 이 앱에는 남기지 않습니다.
        등록은 과제 오너만 할 수 있고, 등록 후 에이전트별 허용 목록에서 쓸 도구를 고릅니다.</p>
      <div className="steps">{STEPS.map((s, i) => <div key={s} className={`step ${i < step ? 'done' : i === step ? 'on' : ''}`}>{i + 1}. {s}</div>)}</div>
      <div className="card stack" style={{ maxWidth: 760 }}>
        {step === 0 && (
          <>
            <Field label="이름" hint="소문자로 시작, 소문자 · 숫자 · 밑줄 2~41자. 과제 안에서 도구 이름이 됩니다">
              <input value={f.name} onChange={(e) => set({ name: e.target.value })} placeholder="weather" />
            </Field>
            <Field label="MCP 서버 주소" hint="https 만 됩니다"><input value={f.url} onChange={(e) => set({ url: e.target.value })} placeholder="https://mcp.example.com/mcp" /></Field>
            <Field label="설명"><input value={f.description} onChange={(e) => set({ description: e.target.value })} /></Field>
            <Field label="위험도" hint="외부로 정보를 보내면 사외 전송 — 에이전트가 부르기 전에 사람 확인을 받습니다">
              <select className="in" value={f.risk} onChange={(e) => set({ risk: e.target.value })}>
                <option value="read">조회</option><option value="write">변경</option><option value="external">사외 전송</option>
              </select>
            </Field>
            <div className="row"><button className="btn primary" disabled={!step0} onClick={() => setStep(1)}>다음</button></div>
          </>
        )}
        {step === 1 && (
          <>
            <Field label="인증 방식">
              <select className="in" value={f.auth} onChange={(e) => set({ auth: e.target.value })}>
                <option value="bearer">공용 토큰</option><option value="oauth_m2m">서비스 계정 (OAuth 클라이언트)</option>
                <option value="oauth_u2m">사용자별 로그인</option>
              </select>
            </Field>
            {f.auth === 'bearer' && <Field label="토큰"><input type="password" value={f.bearer_token} onChange={(e) => set({ bearer_token: e.target.value })} autoComplete="off" /></Field>}
            {f.auth === 'oauth_m2m' && (
              <div className="grid cols-2">
                <Field label="클라이언트 ID"><input value={f.client_id} onChange={(e) => set({ client_id: e.target.value })} /></Field>
                <Field label="클라이언트 비밀"><input type="password" value={f.client_secret} onChange={(e) => set({ client_secret: e.target.value })} autoComplete="off" /></Field>
                <Field label="토큰 주소"><input value={f.token_endpoint} onChange={(e) => set({ token_endpoint: e.target.value })} /></Field>
                <Field label="범위 (선택)"><input value={f.oauth_scope} onChange={(e) => set({ oauth_scope: e.target.value })} /></Field>
              </div>
            )}
            {f.auth === 'oauth_u2m' && (
              <div className="alert info">사용자별 로그인 연결은 공급자 앱 등록 정보가 필요해 연결 관리 화면에서 만듭니다.
                연결을 만든 뒤 도구 카탈로그에 나타나면 허용 목록에서 고르세요.{' '}
                {cat.data?.links?.connections && <a href={cat.data.links.connections} target="_blank" rel="noreferrer">연결 관리 화면 열기</a>}</div>
            )}
            <div className="row">
              <button className="btn" onClick={() => setStep(0)}>이전</button>
              <button className="btn primary" disabled={!step1 || f.auth === 'oauth_u2m'} onClick={() => setStep(2)}>다음</button>
            </div>
          </>
        )}
        {step === 2 && (
          <>
            <dl className="kv">
              <dt>과제</dt><dd>{project.key}</dd><dt>이름</dt><dd className="mono">{f.name}</dd><dt>주소</dt><dd className="mono">{f.url}</dd>
              <dt>인증</dt><dd>{f.auth === 'bearer' ? '공용 토큰' : '서비스 계정'}</dd><dt>위험도</dt><dd>{f.risk}</dd>
            </dl>
            <ProblemAlert error={reg.error} />
            {!reg.data && (
              <div className="row">
                <button className="btn" onClick={() => setStep(1)}>이전</button>
                <button className="btn primary" disabled={reg.isPending} onClick={() => reg.mutate()}>{reg.isPending ? '등록 중…' : '등록'}</button>
              </div>
            )}
            {reg.data && (
              <div className="stack">
                <div className="alert ok">등록했습니다 — <span className="mono">{reg.data.full_name}</span></div>
                {reg.data.tools_error ? <div className="alert warn small">서버가 아직 도구 목록에 답하지 않습니다: {reg.data.tools_error}</div>
                  : <div className="small">제공 도구 {reg.data.tools.length}개: {reg.data.tools.map((t: any) => t.name).join(', ')}</div>}
                <div className="row">
                  <a className="btn" href={reg.data.links.connection} target="_blank" rel="noreferrer">연결 설정 열기</a>
                  <Link className="btn primary" to="/tools/allowlist">에이전트에 허용하기</Link>
                </div>
              </div>
            )}
          </>
        )}
      </div>
    </>
  )
}
