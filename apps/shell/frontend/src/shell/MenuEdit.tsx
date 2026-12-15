// 메뉴 편집 /me/menu — 내 왼쪽 메뉴 보이기 · 순서 · 묶음 접기 · 바로가기 (개인 설정 = 워크스페이스 홈 파일, /api/menu/me).
// 관리자가 잠근 항목(홈 · 작업함 · 허브 · 과제 기본)은 숨길 수 없음. 메뉴는 보이기만 바꾸고 권한은 넓히지 않음.
import { Button, EmptyState, Icon, Toggle, toast } from '../shared/kit'
import { useMyMenu, useSaveMyMenu } from './menuApi'
import { move, toggleItem, type UserMenu } from './nav'
import './menu.css'

export function MenuEdit() {
  const { groups, me, q } = useMyMenu()
  const save = useSaveMyMenu()
  const put = (next: UserMenu, msg?: string) => save.mutate(next, {
    onSuccess: () => msg && toast(msg),
    onError: (e: any) => toast(e?.message || '저장하지 못했습니다', 'err'),
  })
  const reorder = (gid: string, ids: string[], from: number, to: number) => put({ ...me, item_order: { ...(me.item_order || {}), [gid]: move(ids, from, to) } })
  const own = me.shortcuts || []
  return (
    <div className="page menu-edit">
      <div className="page-head">
        <div><h1 className="page-title">메뉴 편집</h1><div className="small muted mt4">내 왼쪽 메뉴에만 적용됩니다 · 관리자가 고정한 항목은 숨길 수 없습니다</div></div>
        <div className="actions"><Button variant="ghost" disabled={save.isPending} onClick={() => put({ shortcuts: me.shortcuts }, '기본 메뉴로 되돌렸습니다')}>기본으로 되돌리기</Button></div>
      </div>
      {(q.data?.warnings || []).map((w) => <div key={w} className="note warn mb8"><Icon name="alert" size={16} /><div className="n-body">{w}</div></div>)}
      <div className="card" style={{ maxWidth: 720 }}>
        {groups.map((g) => {
          const ids = g.items.map((i) => i.id)
          const folded = (me.collapsed || []).includes(g.id)
          return (
            <div key={g.id}>
              <div className="me-row me-group">
                <span className="grow">{g.id === 'head' ? '맨 위' : g.label}</span>
                {g.id !== 'head' && (
                  <label className="row small" style={{ gap: 6 }}>접어 두기
                    <Toggle on={folded} label={`${g.label} 접어 두기`} onChange={(v) => {
                      const c = new Set(me.collapsed || []); if (v) c.add(g.id); else c.delete(g.id)
                      put({ ...me, collapsed: [...c] })
                    }} />
                  </label>
                )}
              </div>
              {g.items.map((it, n) => (
                <div key={it.id} className="me-row">
                  <Icon name={it.icon} size={16} className="faint" />
                  <span className="grow"><span className="strong">{it.label}</span>{it.desc && <span className="xsmall muted" style={{ display: 'block' }}>{it.desc}</span>}</span>
                  {it.state === 'lock' && <span className="badge outline" title="관리자가 고정한 항목">고정</span>}
                  <span className="me-move">
                    <button type="button" aria-label={`${it.label} 위로`} disabled={n === 0} onClick={() => reorder(g.id, ids, n, n - 1)}><Icon name="chevron-up" size={13} /></button>
                    <button type="button" aria-label={`${it.label} 아래로`} disabled={n === ids.length - 1} onClick={() => reorder(g.id, ids, n, n + 1)}><Icon name="chevron-down" size={13} /></button>
                  </span>
                  <Toggle on={it.visible} disabled={it.state === 'lock'} label={`${it.label} 보이기`} onChange={() => put(toggleItem(me, it))} />
                </div>
              ))}
            </div>
          )
        })}
        <div className="me-row me-group"><span className="grow">내 바로가기 (주소)</span></div>
        {own.length === 0 && <div className="me-row small muted">허브에서 별표를 누른 에이전트는 바로가기에 자동으로 보입니다</div>}
        {own.map((s) => (
          <div key={s.to} className="me-row">
            <span className="grow">{s.label}<span className="xsmall muted" style={{ display: 'block' }}>{s.to}</span></span>
            <Button size="xs" variant="ghost" onClick={() => put({ ...me, shortcuts: own.filter((x) => x.to !== s.to) }, '바로가기를 뺐습니다')}>빼기</Button>
          </div>
        ))}
      </div>
      {groups.length === 0 && <EmptyState title="보일 메뉴가 없습니다" />}
    </div>
  )
}
