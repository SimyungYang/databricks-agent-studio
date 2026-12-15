// 흐름 정보 (오른쪽) — 실행 방식 · 일정 및 트리거 · 매개변수 · 실행 신원 · 알림 · 비용 한도 · 점검 결과.
import { Badge, Button, Field, Icon, Note } from '../../shared/kit'
import { CRON_PRESETS, cronHuman, type Flow, type Issue, type RunCfg } from './logic'
import type { JobInfo } from './api'

const MODES: [RunCfg['mode'], string, string][] = [
  ['interactive', '대화형', '사용자 대화 안에서 실시간으로 돕니다'],
  ['batch', '배치 · 예약', '정해진 시간 · 파일 도착 · 표 갱신 때 Lakeflow Jobs 로 돕니다'],
  ['both', '둘 다', '같은 흐름을 대화와 예약 양쪽에서 씁니다'],
]
const TRIGGERS: [string, string][] = [['none', '없음 (일정 · 직접 실행 · API)'], ['file_arrival', '파일 도착'], ['table_update', '표 갱신']]

function List({ value, onChange, placeholder }: { value: string[]; onChange: (v: string[]) => void; placeholder: string }) {
  return <input className="input" value={value.join(', ')} placeholder={placeholder} onChange={(e) => onChange(e.target.value.split(',').map((s) => s.trim()).filter(Boolean))} />
}

export function FlowInfo({ flow, onRun, issues, job, pattern }:
  { flow: Flow; onRun: (r: RunCfg) => void; issues: Issue[]; job?: JobInfo | null; pattern?: string }) {
  const r = flow.run
  const set = (p: Partial<RunCfg>) => onRun({ ...r, ...p })
  const batch = r.mode !== 'interactive'
  const errs = issues.filter((i) => i.level === 'error'), warns = issues.filter((i) => i.level === 'warn')
  return (
    <div className="wf-info">
      <section>
        <h4>점검</h4>
        {!issues.length && <div className="row gap8 small"><Icon name="check" size={14} />고칠 곳이 없습니다</div>}
        {errs.map((i, k) => <Note key={`${k}${i.message}`} tone="err">{i.message}</Note>)}
        {warns.map((i, k) => <Note key={`${k}${i.message}`} tone="warn">{i.message}</Note>)}
      </section>
      <section>
        <h4>실행 방식</h4>
        <div className="wf-modes">
          {MODES.map(([m, l, d]) => (
            <button key={m} type="button" className={`wf-mode ${r.mode === m ? 'on' : ''}`} disabled={pattern === 'supervisor' && m !== 'interactive'} onClick={() => set({ mode: m })}>
              <b>{l}</b><span className="small muted">{d}</span>
            </button>
          ))}
        </div>
        {pattern === 'supervisor' && <div className="small muted">감독형은 대화형으로만 돕니다</div>}
      </section>
      {batch && <>
        <section>
          <h4>일정 및 트리거</h4>
          <Field label="일정" hint={r.schedule ? cronHuman(r.schedule.cron) : 'Quartz 형식 (Jobs 와 같음)'}>
            <div className="row gap8">
              <input className="input mono" placeholder="0 0 7 * * ?" value={r.schedule?.cron || ''}
                onChange={(e) => set({ schedule: e.target.value.trim() ? { cron: e.target.value, timezone: r.schedule?.timezone || 'Asia/Seoul', paused: !!r.schedule?.paused } : null })} />
            </div>
            <div className="wf-vars">{CRON_PRESETS.map(([l, c]) => <button key={c} type="button" className="chip sm" onClick={() => set({ schedule: { cron: c, timezone: 'Asia/Seoul', paused: false } })}>{l}</button>)}</div>
          </Field>
          {r.schedule && <div className="row between small"><span>시간대 {r.schedule.timezone}</span>
            <button type="button" className="link small" onClick={() => set({ schedule: { ...r.schedule!, paused: !r.schedule!.paused } })}>{r.schedule.paused ? '일정 다시 켜기' : '일정 잠시 멈춤'}</button></div>}
          <Field label="트리거">
            <select className="select" value={r.trigger.kind} onChange={(e) => set({ trigger: { ...r.trigger, kind: e.target.value } })}>
              {TRIGGERS.map(([k, l]) => <option key={k} value={k}>{l}</option>)}
            </select>
          </Field>
          {r.trigger.kind === 'file_arrival' && <Field label="지켜볼 볼륨 경로"><input className="input mono" placeholder="/Volumes/카탈로그/스키마/볼륨/폴더/" value={r.trigger.url || ''} onChange={(e) => set({ trigger: { ...r.trigger, url: e.target.value } })} /></Field>}
          {r.trigger.kind === 'table_update' && <Field label="지켜볼 표 (쉼표로)"><List value={r.trigger.tables || []} placeholder="카탈로그.스키마.표" onChange={(v) => set({ trigger: { ...r.trigger, tables: v } })} /></Field>}
          <div className="small muted">연속 실행 · 앞 작업 완료 · 주기 트리거는 Spec 필드 반영 후 열립니다. 외부 시스템은 "지금 실행" API 로 부릅니다.</div>
        </section>
        <section>
          <h4>매개변수</h4>
          {r.parameters.map((p, i) => (
            <div key={i} className="wf-param">
              <input className="input mono" value={p.name} placeholder="이름" onChange={(e) => set({ parameters: r.parameters.map((x, j) => (j === i ? { ...x, name: e.target.value.toLowerCase().replace(/[^a-z0-9_]/g, '_') } : x)) })} />
              <input className="input" value={p.default} placeholder="기본값" onChange={(e) => set({ parameters: r.parameters.map((x, j) => (j === i ? { ...x, default: e.target.value } : x)) })} />
              <button type="button" className="pg-x" aria-label="지우기" onClick={() => set({ parameters: r.parameters.filter((_, j) => j !== i) })}><Icon name="close" size={14} /></button>
            </div>
          ))}
          <Button size="xs" icon="plus" onClick={() => set({ parameters: [...r.parameters, { name: `param_${r.parameters.length + 1}`, default: '', description: '' }] })}>매개변수 더하기</Button>
        </section>
        <section>
          <h4>실행 신원</h4>
          <select className="select" value={r.run_as.kind} onChange={(e) => set({ run_as: { kind: e.target.value as any, application_id: r.run_as.application_id } })}>
            <option value="owner">작업 소유자 (셸 서비스 주체)</option><option value="service_principal">흐름 실행 서비스 주체</option>
          </select>
          {r.run_as.kind === 'service_principal' && <Field label="서비스 주체 application ID"><input className="input mono" value={r.run_as.application_id || ''} onChange={(e) => set({ run_as: { kind: 'service_principal', application_id: e.target.value.trim() } })} /></Field>}
          <div className="small muted">허브 에이전트 노드는 흐름 실행 서비스 주체가 있어야 부를 수 있습니다(관리자 작업 6)</div>
        </section>
        <section>
          <h4>알림</h4>
          <Field label="실패하면 메일"><List value={r.notifications.on_failure} placeholder="이메일, 쉼표로" onChange={(v) => set({ notifications: { ...r.notifications, on_failure: v } })} /></Field>
          <Field label="끝나면 메일"><List value={r.notifications.on_success} placeholder="이메일, 쉼표로" onChange={(v) => set({ notifications: { ...r.notifications, on_success: v } })} /></Field>
          <div className="small muted">Slack · Teams 는 관리자가 만든 알림 대상으로 보냅니다(Spec 필드 반영 대기)</div>
        </section>
      </>}
      <section>
        <h4>비용 한도</h4>
        <Field label="한 번에 부를 수 있는 에이전트 · 도구 수 (대화형)"><input className="input" type="number" min={1} max={200} value={r.limits.max_node_calls} onChange={(e) => set({ limits: { ...r.limits, max_node_calls: Math.max(1, Math.min(200, +e.target.value || 30)) } })} /></Field>
        {batch && <>
          <Field label="실행 시간 제한 (분)"><input className="input" type="number" min={1} max={2880} value={Math.round(r.limits.timeout_s / 60)} onChange={(e) => set({ limits: { ...r.limits, timeout_s: Math.max(60, Math.min(172800, (+e.target.value || 60) * 60)) } })} /></Field>
          <Field label="동시에 돌 수 있는 실행"><input className="input" type="number" min={1} max={100} value={r.limits.max_concurrent_runs} onChange={(e) => set({ limits: { ...r.limits, max_concurrent_runs: Math.max(1, Math.min(100, +e.target.value || 1)) } })} /></Field>
          <Field label="서버리스 예산 정책 ID" hint="비용을 과제 예산에 묶습니다"><input className="input mono" value={r.limits.budget_policy_id || ''} onChange={(e) => set({ limits: { ...r.limits, budget_policy_id: e.target.value.trim() || null } })} /></Field>
        </>}
      </section>
      {batch && (
        <section>
          <h4>배치 작업</h4>
          {job?.exists
            ? <div className="small"><Badge tone="ok">만들어짐</Badge> 태스크 {job.tasks}개 {job.url && <a className="link" href={job.url} target="_blank" rel="noreferrer">Jobs 에서 보기</a>}</div>
            : <div className="small muted">저장한 뒤 "배치 작업 만들기"를 누르면 Lakeflow Jobs 에 만들어집니다</div>}
        </section>
      )}
    </div>
  )
}
