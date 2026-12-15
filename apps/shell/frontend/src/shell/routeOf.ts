/** 목업 디자인 층 route() 와 같은 판정 — <html data-route> 값 (화면별 디자인 규칙 [data-route='home'] 등이 씀) */
export function routeOf(pathname: string): string {
  const h = pathname.replace(/^\/+/, '').split('/')
  return h[0] === 'hub' && h[1] ? 'hub-detail' : h[0] === 'agents' && h[1] && h[1] !== 'new' ? 'agent-detail' : h[0] || 'home'
}
