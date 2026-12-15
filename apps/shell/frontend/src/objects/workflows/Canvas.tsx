// 흐름 캔버스 — SVG node graph (Jobs 태스크 그래프와 같은 조작): 끌어 옮기기 · 오른쪽 점에서 끌어 잇기 · 배경 끌어 이동 ·
// Ctrl/⌘ + 휠 확대 · 선택한 노드 위 메뉴(다음 노드 더하기 · 복제 · 끄기 · 지우기) · 연결선 눌러 지우기.
import { useEffect, useRef, useState, type PointerEvent as RPE } from 'react'
import { Icon } from '../../shared/kit'
import { KIND, NODE_H, NODE_W, RUN_LABEL, edgePath, subtitle, type Flow, type Issue, type NodeRunState } from './logic'

export interface View { s: number; tx: number; ty: number }
type Drag = { kind: 'node'; id: string; dx: number; dy: number; moved: boolean } | { kind: 'pan'; x: number; y: number; tx: number; ty: number }
  | { kind: 'link'; from: string; x: number; y: number } | null

export function Canvas({ flow, view, setView, selected, onSelect, onMove, onConnect, onDisconnect, states, issues, onAddAfter,
  onDuplicate, onToggle, onDelete, readOnly, onDropPart, marks }: {
  flow: Flow; view: View; setView: (v: View) => void; selected: string | null; onSelect: (id: string | null) => void
  onMove: (id: string, x: number, y: number) => void; onConnect: (from: string, to: string) => void; onDisconnect: (from: string, to: string) => void
  states?: Record<string, { state: NodeRunState; round?: number }>; issues: Record<string, Issue[]>
  onAddAfter: (id: string) => void; onDuplicate: (id: string) => void; onToggle: (id: string) => void; onDelete: (id: string) => void; readOnly?: boolean
  /** 부품 끌어 놓기 — 놓은 곳(캔버스 좌표)과 그 아래 노드(있으면 그 뒤에 이음) */
  onDropPart?: (x: number, y: number, overNode: string | null) => void
  /** 말로 고치기 제안 미리 보기 — 더할 · 바뀔 노드 표시 */
  marks?: Record<string, 'added' | 'changed'>
}) {
  const box = useRef<HTMLDivElement>(null)
  const [drag, setDrag] = useState<Drag>(null)
  const [hoverEdge, setHoverEdge] = useState<string | null>(null)
  const [pos, setPos] = useState<Record<string, { x: number; y: number }>>({})
  const P = (id: string) => pos[id] || flow.nodes.find((n) => n.id === id)?.ui || { x: 0, y: 0 }

  useEffect(() => { setPos({}) }, [flow])

  const toWorld = (cx: number, cy: number) => {
    const r = box.current!.getBoundingClientRect()
    return { x: (cx - r.left - view.tx) / view.s, y: (cy - r.top - view.ty) / view.s }
  }

  useEffect(() => {
    const el = box.current
    if (!el) return
    const wheel = (e: WheelEvent) => {
      if (!(e.ctrlKey || e.metaKey)) return
      e.preventDefault()
      const r = el.getBoundingClientRect()
      const s = Math.min(2, Math.max(0.3, view.s * (e.deltaY < 0 ? 1.1 : 0.9)))
      const mx = e.clientX - r.left, my = e.clientY - r.top
      setView({ s, tx: mx - ((mx - view.tx) / view.s) * s, ty: my - ((my - view.ty) / view.s) * s })
    }
    el.addEventListener('wheel', wheel, { passive: false })
    return () => el.removeEventListener('wheel', wheel)
  }, [view, setView])

  const [linkEnd, setLinkEnd] = useState<{ x: number; y: number } | null>(null)
  const move = (e: RPE) => {
    if (!drag) return
    if (drag.kind === 'pan') setView({ ...view, tx: drag.tx + e.clientX - drag.x, ty: drag.ty + e.clientY - drag.y })
    if (drag.kind === 'node') {
      const w = toWorld(e.clientX, e.clientY)
      setPos((p) => ({ ...p, [drag.id]: { x: w.x - drag.dx, y: w.y - drag.dy } }))
      if (!drag.moved) setDrag({ ...drag, moved: true })
    }
    if (drag.kind === 'link') setLinkEnd(toWorld(e.clientX, e.clientY))
  }
  const up = (e: RPE) => {
    if (drag?.kind === 'node' && drag.moved && pos[drag.id]) onMove(drag.id, pos[drag.id].x, pos[drag.id].y)
    if (drag?.kind === 'link') {
      const w = toWorld(e.clientX, e.clientY)
      const hit = flow.nodes.find((n) => { const p = P(n.id); return w.x >= p.x && w.x <= p.x + NODE_W && w.y >= p.y && w.y <= p.y + NODE_H })
      if (hit && hit.id !== drag.from) onConnect(drag.from, hit.id)
    }
    setDrag(null)
    setLinkEnd(null)
  }

  const sel = selected ? flow.nodes.find((n) => n.id === selected) : null
  const selP = sel ? P(sel.id) : null
  const loops = flow.nodes.filter((n) => n.kind === 'loop' && n.loop?.body.length)

  return (
    <div ref={box} className={`wf-canvas ${drag?.kind === 'pan' ? 'panning' : ''}`} onPointerMove={move} onPointerUp={up} onPointerLeave={up}
      onDragOver={(e) => { if (onDropPart && !readOnly && e.dataTransfer.types.includes('text/x-flow-part')) { e.preventDefault(); e.dataTransfer.dropEffect = 'copy' } }}
      onDrop={(e) => {
        if (!onDropPart || readOnly || !e.dataTransfer.types.includes('text/x-flow-part')) return
        e.preventDefault()
        const w = toWorld(e.clientX, e.clientY)
        const hit = flow.nodes.find((n) => { const p = P(n.id); return w.x >= p.x && w.x <= p.x + NODE_W && w.y >= p.y && w.y <= p.y + NODE_H })
        onDropPart(Math.round(w.x - NODE_W / 2), Math.round(w.y - NODE_H / 2), hit && hit.kind !== 'output' ? hit.id : null)
      }}
      onPointerDown={(e) => { if (e.target === e.currentTarget || (e.target as Element).classList.contains('wf-bg')) { onSelect(null); setDrag({ kind: 'pan', x: e.clientX, y: e.clientY, tx: view.tx, ty: view.ty }) } }}>
      <svg className="wf-svg" width="100%" height="100%">
        <defs>
          <marker id="wf-arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
            <path d="M0,0 L10,5 L0,10 z" className="wf-arrowhead" />
          </marker>
          <pattern id="wf-dots" width={20 * view.s} height={20 * view.s} patternUnits="userSpaceOnUse" x={view.tx} y={view.ty}>
            <circle cx={1} cy={1} r={1} className="wf-dot" />
          </pattern>
        </defs>
        <rect className="wf-bg" width="100%" height="100%" fill="url(#wf-dots)" />
        <g transform={`translate(${view.tx},${view.ty}) scale(${view.s})`}>
          {loops.map((l) => {
            const ps = l.loop!.body.map(P)
            if (!ps.length) return null
            const x = Math.min(...ps.map((p) => p.x)) - 14, y = Math.min(...ps.map((p) => p.y)) - 26
            const w = Math.max(...ps.map((p) => p.x)) + NODE_W + 14 - x, h = Math.max(...ps.map((p) => p.y)) + NODE_H + 14 - y
            const lp = P(l.id)
            return (
              <g key={`loop-${l.id}`}>
                <rect x={x} y={y} width={w} height={h} rx={12} className="wf-loop-box" />
                <text x={x + 10} y={y + 16} className="wf-loop-label">{l.name || '반복'} 안</text>
                <path d={`M${lp.x + NODE_W / 2},${lp.y + NODE_H} L${lp.x + NODE_W / 2},${lp.y + NODE_H + 10} L${x + w / 2},${y}`} className="wf-loop-link" />
              </g>
            )
          })}
          {flow.edges.map((e) => {
            const key = `${e.from}>${e.to}`
            const a = P(e.from), b = P(e.to)
            const d = edgePath(a, b)
            const off = flow.nodes.find((n) => n.id === e.from)?.disabled || flow.nodes.find((n) => n.id === e.to)?.disabled
            const back = b.x < a.x + NODE_W - 8
            const mx = (a.x + NODE_W + b.x) / 2, my = back ? Math.max(a.y, b.y) + NODE_H * 1.5 + 30 : (a.y + b.y) / 2 + NODE_H / 2
            const lw = Math.min(150, 14 + (e.label || '').length * 11)
            return (
              <g key={key} className={`wf-edge ${off ? 'off' : ''} ${back ? 'back' : ''} ${hoverEdge === key ? 'hover' : ''}`}
                onPointerEnter={() => setHoverEdge(key)} onPointerLeave={() => setHoverEdge(null)}>
                <path d={d} className="wf-edge-hit" onClick={() => !readOnly && onDisconnect(e.from, e.to)} />
                <path d={d} className="wf-edge-line" markerEnd="url(#wf-arrow)" />
                {!e.branch && e.label && <g transform={`translate(${mx},${my})`}><rect x={-lw / 2} y={-10} width={lw} height={20} rx={10} className="wf-branch label" />
                  <text textAnchor="middle" y={4} className="wf-branch-t">{e.label.length > 12 ? `${e.label.slice(0, 12)}…` : e.label}</text><title>{e.label}</title></g>}
                {e.branch && <g transform={`translate(${mx},${my})`}><rect x={-20} y={-10} width={40} height={20} rx={10} className={`wf-branch ${e.branch}`} />
                  <text textAnchor="middle" y={4} className="wf-branch-t">{e.branch === 'true' ? '맞음' : e.branch === 'false' ? '아님' : e.branch}</text></g>}
                {hoverEdge === key && !readOnly && <g transform={`translate(${mx},${my - (e.branch ? 22 : 0)})`} className="wf-edge-x" onClick={() => onDisconnect(e.from, e.to)}>
                  <circle r={9} /><text textAnchor="middle" y={4}>×</text><title>연결 지우기</title></g>}
              </g>
            )
          })}
          {drag?.kind === 'link' && linkEnd && <path d={edgePath(P(drag.from), { x: linkEnd.x, y: linkEnd.y - NODE_H / 2 })} className="wf-edge-line ghost" />}
          {flow.nodes.map((n) => {
            const p = P(n.id)
            const st = states?.[n.id]
            const iss = issues[n.id] || []
            const bad = iss.some((i) => i.level === 'error')
            const k = KIND[n.kind]
            return (
              <g key={n.id} transform={`translate(${p.x},${p.y})`}
                className={`wf-node k-${n.kind} ${selected === n.id ? 'sel' : ''} ${n.disabled ? 'off' : ''} ${bad ? 'bad' : ''} ${st ? `st-${st.state}` : ''} `}
                onPointerDown={(e) => {
                  e.stopPropagation()
                  onSelect(n.id)
                  if (readOnly) return
                  const w = toWorld(e.clientX, e.clientY)
                  setDrag({ kind: 'node', id: n.id, dx: w.x - p.x, dy: w.y - p.y, moved: false })
                }}>
                <rect width={NODE_W} height={NODE_H} rx={10} className="wf-node-box" />
                <rect width={4} height={NODE_H - 16} x={0} y={8} rx={2} className="wf-node-bar" />
                <foreignObject x={10} y={8} width={NODE_W - 20} height={NODE_H - 14}>
                  <div className="wf-node-body">
                    <div className="wf-node-t"><Icon name={k.icon} size={14} /><span>{n.name || k.label}</span></div>
                    <div className="wf-node-s">{n.disabled ? '꺼짐 — 건너뜀' : subtitle(n)}</div>
                  </div>
                </foreignObject>
                {st && <g transform={`translate(${NODE_W - 8},-8)`}><rect x={-56} y={0} width={56} height={18} rx={9} className={`wf-st ${st.state}`} />
                  <text x={-28} y={13} textAnchor="middle" className="wf-st-t">{RUN_LABEL[st.state]}{st.round ? ` ${st.round}회` : ''}</text></g>}
                {marks?.[n.id] && <g transform="translate(8,-8)"><rect x={0} y={0} width={44} height={18} rx={9} className={`wf-st ${marks[n.id] === 'added' ? 'succeeded' : 'waiting'}`} />
                  <text x={22} y={13} textAnchor="middle" className="wf-st-t">{marks[n.id] === 'added' ? '더함' : '바뀜'}</text></g>}
                {!st && iss.length > 0 && <g transform={`translate(${NODE_W - 10},-8)`}><circle r={9} className={`wf-iss ${bad ? 'err' : 'warn'}`} /><text y={4} textAnchor="middle" className="wf-iss-t">!</text>
                  <title>{iss.map((i) => i.message).join('\n')}</title></g>}
                {n.kind !== 'output' && !readOnly && (
                  <circle cx={NODE_W} cy={NODE_H / 2} r={6} className="wf-port"
                    onPointerDown={(e) => { e.stopPropagation(); setDrag({ kind: 'link', from: n.id, x: e.clientX, y: e.clientY }) }}>
                    <title>끌어서 다음 노드와 잇기</title>
                  </circle>
                )}
                {n.kind !== 'input' && <circle cx={0} cy={NODE_H / 2} r={4} className="wf-port in" />}
              </g>
            )
          })}
        </g>
      </svg>
      {sel && selP && !readOnly && (
        <div className="wf-node-menu" style={{ left: selP.x * view.s + view.tx, top: selP.y * view.s + view.ty - 40 }}>
          {sel.kind !== 'output' && <button type="button" title="다음 노드 더하기" onClick={() => onAddAfter(sel.id)}><Icon name="plus" size={14} />다음</button>}
          {sel.kind !== 'input' && sel.kind !== 'output' && <>
            <button type="button" title="복제" onClick={() => onDuplicate(sel.id)}><Icon name="copy" size={14} />복제</button>
            <button type="button" title={sel.disabled ? '켜기' : '끄기'} onClick={() => onToggle(sel.id)}><Icon name={sel.disabled ? 'play' : 'pause'} size={14} />{sel.disabled ? '켜기' : '끄기'}</button>
            <button type="button" className="danger" title="지우기" onClick={() => onDelete(sel.id)}><Icon name="trash" size={14} />지우기</button>
          </>}
        </div>
      )}
    </div>
  )
}
