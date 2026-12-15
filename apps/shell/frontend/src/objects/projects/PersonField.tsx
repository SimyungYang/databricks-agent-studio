// 사람 고르기 칸 — 공용 UserPicker(SSO 디렉터리 검색)를 이메일 값으로 감쌉니다.
import { UserPicker, type DirEntry } from '../../shared/kit'

export function PersonField(props: { value?: string; onChange?: (v: string) => void; multi?: boolean; values?: string[];
  onValues?: (v: string[]) => void; disabled?: boolean; placeholder?: string; kind?: 'user' | 'group' | 'both' }) {
  const toEntries = (xs: string[]): DirEntry[] => xs.filter(Boolean).map((e) => ({ kind: e.includes('@') ? 'user' : 'group', name: e, email: e.includes('@') ? e : null }))
  const id = (d: DirEntry) => d.email || d.name
  if (props.multi) {
    return <UserPicker kind={props.kind || 'user'} value={toEntries(props.values || [])} disabled={props.disabled} placeholder={props.placeholder}
      onChange={(v) => props.onValues?.(v.map(id))} />
  }
  return <UserPicker kind={props.kind || 'user'} single value={toEntries(props.value ? [props.value] : [])} disabled={props.disabled} placeholder={props.placeholder}
    onChange={(v) => props.onChange?.(v[0] ? id(v[0]) : '')} />
}
