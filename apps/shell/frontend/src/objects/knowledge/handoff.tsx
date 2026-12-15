// "Databricks 에서 마저 만들기" — 셸에 그 기능의 사용자 권한이 아직 없을 때, 입력한 값을 그대로 보여 주고 Databricks 화면으로 보냅니다.
import { Button, Card, Details, toast } from '../../shared/kit'

export interface Handoff { link: string; title: string; values: [string, string][]; json?: unknown }

export function HandoffCard({ h }: { h: Handoff }) {
  const copy = async () => {
    await navigator.clipboard?.writeText(h.json ? JSON.stringify(h.json, null, 2) : h.values.map(([k, v]) => `${k}: ${v}`).join('\n'))
    toast('값을 복사했습니다')
  }
  return (
    <Card>
      <div className="between"><b className="strong">Databricks 에서 마저 만들기 — {h.title}</b>
        <div className="row nowrap"><Button size="sm" variant="ghost" onClick={copy}>값 복사</Button>
          <a className="btn sm primary" href={h.link} target="_blank" rel="noreferrer">Databricks 에서 열기</a></div></div>
      <p className="xsmall muted mt8">이 단계는 아직 셸에서 대신 만들 수 없습니다. 아래 값을 그대로 넣으면 됩니다 — 만든 뒤 이 화면을 새로 고치면 이어집니다.</p>
      <div className="stack tight mt8">{h.values.map(([k, v]) => <div key={k} className="small"><span className="muted">{k}</span> · <span className="pre">{v}</span></div>)}</div>
      {!!h.json && <Details title="자세히 (설정 원문)" rows={[['JSON', JSON.stringify(h.json)]]} />}
    </Card>
  )
}
