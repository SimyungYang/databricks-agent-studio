import { useMe } from '../../shared/me'
import { useProject } from '../../shared/store'
import { STATUS, STEP_LABEL } from './util'

export function ConnStatus({ value }: { value?: string | null }) {
  const s = STATUS[value || ''] || { label: value || '—', tone: 'info' }
  return <span className={`badge ${s.tone}`}>{s.label}</span>
}

/** Project chooser limited to projects where the caller can build (owners · developers). */
export function ProjectPicker({ value, onChange, builderOnly = true }: { value: string; onChange: (k: string) => void; builderOnly?: boolean }) {
  const me = useMe()
  const items = (me.data?.projects || []).filter((p) => p.status === 'active' && (!builderOnly || me.data?.is_admin
    || p.roles.includes('owners') || p.roles.includes('developers')))
  return (
    <select className="in" value={value} onChange={(e) => onChange(e.target.value)}>
      <option value="">과제 선택</option>
      {items.map((p) => <option key={p.key} value={p.key}>{p.name} ({p.key})</option>)}
    </select>
  )
}

export function useProjectKey(): [string, (k: string) => void] {
  const p = useProject()
  return [p.key || '', (k: string) => p.set(k || null)]
}

export function StepList({ steps }: { steps?: any[] }) {
  if (!steps?.length) return null
  return (
    <table className="t">
      <thead><tr><th>단계</th><th>상태</th><th>시간</th><th>내용</th></tr></thead>
      <tbody>{steps.map((s, i) => (
        <tr key={i}>
          <td>{STEP_LABEL[s.step] || s.step}</td>
          <td><span className={`badge ${s.status === 'succeeded' ? 'ok' : 'err'}`}>{s.status === 'succeeded' ? '완료' : '실패'}</span></td>
          <td className="small">{s.seconds}초</td>
          <td className="small mono">{summarizeDetail(s.detail)}</td>
        </tr>
      ))}</tbody>
    </table>
  )
}

function summarizeDetail(d: any): string {
  if (d == null) return ''
  if (typeof d === 'string') return d.slice(0, 200)
  if (d.by_folder) return d.by_folder.map((f: any) => `${f.folder}: ${f.groups.join(',')} (${f.chunks})`).join(' · ')
  if (d.tests) return `${d.passed ?? d.tests.length}/${d.tests.length} 통과`
  if (d.granted) return d.granted.map((g: any) => `${g.group_name}=${g.permission_level}`).join(' · ')
  return Object.entries(d).filter(([, v]) => typeof v !== 'object').map(([k, v]) => `${k} ${v}`).join(' · ').slice(0, 200)
}

export function Steps({ labels, at, onPick }: { labels: string[]; at: number; onPick?: (i: number) => void }) {
  return (
    <div className="steps">
      {labels.map((l, i) => (
        <button key={l} type="button" className={`step ${i === at ? 'on' : i < at ? 'done' : ''}`} onClick={() => onPick?.(i)}>
          {i + 1} {l}
        </button>
      ))}
    </div>
  )
}
