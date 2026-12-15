// T194S — 공용 부품이 목업 class 로 그려지는지 · 아이콘 이름이 모두 콘솔 세트에 있는지
import { describe, expect, it } from 'vitest'
import { renderToStaticMarkup as html } from 'react-dom/server'
import { CONSOLE_ICONS } from '../theme/consoleIcons'
import { ICON_NAMES, iconKey } from '../theme/icons'
import { routeOf } from '../../shell/routeOf'
import { Badge, Button, Chip, Note, PageHead, Kpi } from './primitives'
import { EmptyState } from './states'
import { Pagination } from './Pagination'
import { Icon } from './Icon'
import { BrandMark } from '../theme/brand/BrandMark'
import { MemoryRouter } from 'react-router-dom'

describe('icons (목업 콘솔 세트)', () => {
  it('every app icon name has a console drawing', () => {
    const miss = ICON_NAMES.filter((n) => !CONSOLE_ICONS[iconKey(n)])
    expect(miss).toEqual([])
  })
  it('mockup aliases resolve', () => {
    expect(iconKey('store')).toBe('hub'); expect(iconKey('bot')).toBe('agent'); expect(iconKey('right')).toBe('chevron-right')
  })
  it('renders the svg itself with as-ic class (no wrapper span)', () => {
    const s = html(<Icon name="bell" size={19} />)
    expect(s.startsWith('<svg')).toBe(true)
    expect(s).toContain('class="as-ic as-ic-bell"')
  })
})

describe('kit → mockup classes', () => {
  it('Button: variant/size → btn classes, icon-only → ico-only', () => {
    expect(html(<Button variant="primary" size="sm">게시</Button>)).toContain('class="btn primary sm"')
    expect(html(<Button variant="success">ok</Button>)).toContain('class="btn green"')
    expect(html(<Button icon="close" aria-label="닫기" />)).toContain('ico-only')
  })
  it('Badge tones carry mockup color names', () => {
    expect(html(<Badge tone="ok">사용 중</Badge>)).toContain('class="badge green ok"')
    expect(html(<Badge tone="outline">노코드</Badge>)).toContain('class="badge outline"')
    expect(html(<Badge>3</Badge>)).toContain('class="badge"')
  })
  it('Chip · Note have no inline icons (mockup hides them)', () => {
    expect(html(<Chip on icon="star">즐겨찾기</Chip>)).toBe('<button type="button" class="chip on">즐겨찾기</button>')
    expect(html(<Note tone="warn">주의</Note>)).not.toContain('<svg')
    expect(html(<Note tone="brand">x</Note>)).toContain('note lava')
  })
  it('PageHead · Kpi · EmptyState markup', () => {
    const ph = html(<PageHead title="에이전트" actions={<Button>새</Button>} />)
    expect(ph).toContain('class="page-head"'); expect(ph).toContain('class="page-title"'); expect(ph).toContain('class="actions"')
    expect(html(<Kpi k="대기" v="3" d="오늘" />)).toContain('class="d muted"')
    const e = html(<EmptyState title="아직 없습니다">설명</EmptyState>)
    expect(e).toContain('statebox sb-empty'); expect(e).toContain('<b>아직 없습니다</b>')
  })
  it('Pagination: one page = "전체 N개" (as-single), many = .pg > .pgb', () => {
    expect(html(<Pagination page={1} size={20} total={8} onPage={() => {}} />)).toContain('pager as-single')
    const m = html(<Pagination page={2} size={20} total={95} onPage={() => {}} onSize={() => {}} />)
    expect(m).toContain('class="pg"'); expect(m).toContain('class="pgb on"'); expect(m).toContain('21-40 / 95개')
  })
  it('BrandMark = mockup .brand (mark · Agent Studio · Beta)', () => {
    const b = html(<MemoryRouter><BrandMark /></MemoryRouter>)
    expect(b).toContain('class="brand"'); expect(b).toContain('as-app-name'); expect(b).toContain('class="as-beta">Beta')
    expect(html(<BrandMark badge={null} />)).not.toContain('as-beta')
  })
})

describe('routeOf (data-route)', () => {
  it('maps like the mockup design layer', () => {
    expect(routeOf('/home')).toBe('home'); expect(routeOf('/')).toBe('home')
    expect(routeOf('/hub')).toBe('hub'); expect(routeOf('/hub/abc/chat')).toBe('hub-detail')
    expect(routeOf('/agents')).toBe('agents'); expect(routeOf('/agents/new')).toBe('agents'); expect(routeOf('/agents/x/build')).toBe('agent-detail')
    expect(routeOf('/admin/overview')).toBe('admin')
  })
})
