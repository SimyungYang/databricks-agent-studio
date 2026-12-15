// 작업함 페이지 /inbox — 목업 InboxPage (T83 · T190A): 처리할 것 · 내 요청 · 처리한 것, 찾기 · 과제 · 종류 거르기, 목록 + 오른쪽 상세,
// 같은 종류 여러 건 한꺼번에 처리. 항목 · 처리는 /api/inbox 등록 종류가 정함(규약 docs/impl-v3-a.md 3장).
import { Fragment, useEffect, useMemo, useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { Button, EmptyState, ErrorState, Icon, Loading, Modal, fmtAgo, fmtTime, toast } from '../shared/kit'
import { useWho } from '../shared/role'
import { filterInbox, kindCounts, useDecide, useInbox, type InboxAction, type InboxItem } from './inboxApi'

type Tab = 'todo' | 'mine' | 'done'
const TABS: [Tab, string][] = [['todo', '처리할 것'], ['mine', '내 요청'], ['done', '처리한 것']]
const KIND_MAX = 6
const APPROVER = { owner: '과제 오너', admin: '관리자', self: '나' } as const

function stTone(s?: string | null) {
  return s === 'approved' || s === 'done' ? 'ok' : s === 'rejected' || s === 'cancelled' ? 'err' : 'warn'
}

export function InboxPage() {
  const q = useInbox()
  const who = useWho()
  const nav = useNavigate()
  const decide = useDecide()
  const [params, setParams] = useSearchParams()
  const tab = (['todo', 'mine', 'done'].includes(params.get('tab') || '') ? params.get('tab') : 'todo') as Tab
  const sel = params.get('item')
  const [txt, setTxt] = useState('')
  const [project, setProject] = useState('')
  const [kinds, setKinds] = useState<string[]>([])
  const [kMore, setKMore] = useState(false)
  const [picks, setPicks] = useState<string[]>([])
  const [reason, setReason] = useState<{ items: InboxItem[]; action: InboxAction } | null>(null)
  const [memo, setMemo] = useState('')
  const setTab = (t: Tab) => { setParams({ tab: t }, { replace: true }); setKinds([]); setPicks([]) }
  const select = (id: string) => { const p = new URLSearchParams(params); p.set('item', id); setParams(p, { replace: true }) }

  const all = (q.data?.[tab] || []) as InboxItem[]
  const projects = useMemo(() => [...new Map(all.filter((i) => i.project).map((i) => [i.project!.key, i.project!.name])).entries()], [all])
  const base = filterInbox(all, { q: txt, project })
  const kc = kindCounts(base)
  const list = filterInbox(base, { kinds })
  const cur = list.find((i) => i.id === sel) || list[0]
  const pk = picks.map((id) => list.find((i) => i.id === id)).filter(Boolean) as InboxItem[]
  const pkKind = pk[0]?.kind
  const canPick = (i: InboxItem) => tab === 'todo' && !!i.actions?.length && (!pkKind || i.kind === pkKind)
  useEffect(() => { setPicks((p) => p.filter((id) => list.some((i) => i.id === id))) }, [q.data, tab]) // eslint-disable-line react-hooks/exhaustive-deps

  const run = async (items: InboxItem[], action: InboxAction, comment?: string) => {
    try {
      const r = await decide.mutateAsync({ ids: items.map((i) => i.id), action: action.id, comment })
      setPicks([]); setReason(null); setMemo('')
      if (r.failed) toast(`${r.ok}건 ${action.label} · ${r.failed}건 처리하지 못했습니다 — ${r.items.find((x) => !x.ok)?.title || ''}`, 'err')
      else toast(items.length > 1 ? `${items.length}건 ${action.label} — 요청한 사람에게 알렸습니다` : `${action.label} — ${items[0].by || '요청한 사람'} 님에게 알렸습니다`)
    } catch (e: any) {
      toast(e?.message || '처리하지 못했습니다', 'err')
    }
  }
  const act = (items: InboxItem[], a: InboxAction) => (a.reason ? setReason({ items, action: a }) : run(items, a))

  return (
    <div className="page ibx-page">
      <div className="page-head"><div><h1 className="page-title">작업함</h1></div></div>
      <div className="tabs">
        {TABS.map(([k, l]) => <button key={k} type="button" className={`tab ${tab === k ? 'on' : ''}`} onClick={() => setTab(k)}>{l}<span className={`n ${k === 'todo' ? 'alert' : ''}`}>{q.data?.[k]?.length ?? 0}</span></button>)}
      </div>
      <div className="ibx-filters">
        <div className="row" style={{ gap: 8, flexWrap: 'wrap' }}>
          <input className="input ibx-q" placeholder="종류 · 제목 · 요청자로 찾기" value={txt} onChange={(e) => setTxt(e.target.value)} aria-label="작업함 찾기" />
          <select className="select" style={{ width: 220 }} value={project} onChange={(e) => setProject(e.target.value)} aria-label="과제 거르기">
            <option value="">모든 과제</option>
            {projects.map(([k, n]) => <option key={k} value={k}>{n}</option>)}
          </select>
        </div>
        <div className="chips ibx-kinds mt8">
          <button type="button" className={`chip ${!kinds.length ? 'on' : ''}`} onClick={() => setKinds([])}>모든 종류 {base.length}</button>
          {(kMore ? kc : kc.slice(0, KIND_MAX)).map(([k, l, n]) => (
            <button key={k} type="button" className={`chip ${kinds.includes(k) ? 'on' : ''}`} onClick={() => setKinds(kinds.includes(k) ? kinds.filter((x) => x !== k) : [...kinds, k])}>{l} {n}</button>
          ))}
          {kc.length > KIND_MAX && <button type="button" className="chip" onClick={() => setKMore(!kMore)}>{kMore ? '접기' : `더 보기 ${kc.length - KIND_MAX}`}</button>}
        </div>
      </div>
      {(q.data?.warnings || []).map((w) => <div key={w} className="note warn mb8"><Icon name="alert" size={16} /><div className="n-body">{w}</div></div>)}
      {tab === 'todo' && pk.length > 0 && (
        <div className="ibx-bulk">
          <b>{pk.length}건 선택</b><span className="muted">{pk[0].kind_label}</span>
          {list.filter((i) => i.kind === pkKind && i.actions?.length).length > pk.length &&
            <a className="tp-link" role="button" onClick={() => setPicks(list.filter((i) => i.kind === pkKind && i.actions?.length).map((i) => i.id))}>같은 종류 모두 고르기</a>}
          <span style={{ flex: 1 }} />
          {(pk[0].actions || []).map((a, n) => <Button key={a.id} size="sm" variant={n === 0 ? 'primary' : 'secondary'} disabled={decide.isPending} onClick={() => act(pk, a)}>모두 {a.label}</Button>)}
          <Button size="sm" variant="ghost" onClick={() => setPicks([])}>선택 해제</Button>
        </div>
      )}
      {q.isLoading && <Loading />}
      {q.error && <ErrorState error={q.error} onRetry={() => q.refetch()} />}
      {q.data && (
        <div className="ibx-grid">
          <div className="card ibx-list">
            {list.length ? list.map((i) => {
              const on = cur?.id === i.id
              const cp = canPick(i)
              return (
                <div key={i.id} className={`ibx-row ${on ? 'on' : ''}`} onClick={() => select(i.id)} role="button" tabIndex={0} onKeyDown={(e) => e.key === 'Enter' && select(i.id)}>
                  {tab === 'todo' && (
                    <input type="checkbox" checked={picks.includes(i.id)} disabled={!cp} aria-label="고르기"
                      title={cp ? '' : i.screen ? '화면에서 처리합니다' : '같은 종류만 함께 고를 수 있습니다'}
                      onClick={(e) => e.stopPropagation()} onChange={() => setPicks(picks.includes(i.id) ? picks.filter((x) => x !== i.id) : [...picks, i.id])} />
                  )}
                  <div className="ibx-main">
                    <div className="ibx-k">{i.kind_label}{i.project && <span className="ibx-pj"> · {i.project.name}</span>}{i.self_approve && <span className="badge amber" style={{ marginLeft: 6, height: 18 }}>{i.self_approve_label}</span>}</div>
                    <div className="ibx-t">{i.title}</div>
                    <div className="ibx-s">{[i.sub, i.at ? fmtAgo(i.at) : ''].filter(Boolean).join(' · ')}</div>
                  </div>
                  {i.status_label && <span className={`badge ${stTone(i.status)}`}>{i.status_label}</span>}
                </div>
              )
            }) : (
              <EmptyState icon="check" title={tab === 'todo' ? '처리할 것이 없습니다' : tab === 'mine' ? '보낸 요청이 없습니다' : '처리한 것이 없습니다'}>
                {(txt || project || kinds.length) ? '거르기를 풀면 더 보입니다.' : null}
              </EmptyState>
            )}
          </div>
          <div className="ibx-side">
            {cur ? (
              <div className="card pad ibx-detail">
                <div className="small muted">{cur.kind_label}{cur.project ? ` · ${cur.project.name}` : ''}</div>
                <h3 className="ibx-dt">{cur.title}</h3>
                {cur.sub && <div className="small muted">{cur.sub}</div>}
                <div className="ibx-kv">
                  {cur.by && <><span className="k">요청한 사람</span><span>{cur.by}</span></>}
                  {cur.at && <><span className="k">시각</span><span>{fmtTime(cur.at)}</span></>}
                  {cur.approver && <><span className="k">처리하는 사람</span><span>{APPROVER[cur.approver]}</span></>}
                  {cur.status_label && <><span className="k">상태</span><span><span className={`badge ${stTone(cur.status)}`}>{cur.status_label}</span></span></>}
                  {(cur.rows || []).map(([k, v]) => <Fragment key={k}><span className="k">{k}</span><span>{v}</span></Fragment>)}
                </div>
                {tab === 'todo' && cur.by && who.selfReqWhy(cur.by) && <div className={`note mt12 ${cur.self_approve ? 'warn' : ''}`}><div className="n-body small">{who.selfReqWhy(cur.by)}</div></div>}
                <div className="row mt16 ibx-acts" style={{ gap: 8 }}>
                  {tab === 'todo' && (cur.actions || []).map((a, n) => (
                    <Button key={a.id} size="sm" variant={n === 0 ? 'primary' : 'secondary'} disabled={decide.isPending} onClick={() => act([cur], a)}>{a.label}</Button>
                  ))}
                  <Button size="sm" variant={tab === 'todo' && cur.screen ? 'primary' : 'ghost'} onClick={() => nav(cur.to)}>
                    {tab === 'todo' && cur.screen ? '열어서 처리' : '화면 열기'}
                  </Button>
                </div>
              </div>
            ) : <div className="card pad small muted">왼쪽에서 항목을 고르면 내용이 보입니다</div>}
          </div>
        </div>
      )}
      {reason && (
        <Modal title={`${reason.action.label} 사유`} onClose={() => setReason(null)} footer={<>
          <Button variant="ghost" onClick={() => setReason(null)}>취소</Button>
          <Button variant="primary" disabled={!memo.trim() || decide.isPending} onClick={() => run(reason.items, reason.action, memo.trim())}>{reason.items.length > 1 ? `${reason.items.length}건 ` : ''}{reason.action.label}</Button>
        </>}>
          <div className="small muted mb8">요청한 사람의 "내 요청"에 이 사유가 보입니다.</div>
          {reason.items.slice(0, 5).map((i) => <div key={i.id} className="small">· {i.title}</div>)}
          <textarea className="input mt12" rows={4} style={{ width: '100%' }} autoFocus value={memo} onChange={(e) => setMemo(e.target.value)} placeholder="예) 공개 범위를 과제 · 팀으로 줄여 다시 요청해 주세요" aria-label="사유" />
        </Modal>
      )}
    </div>
  )
}
