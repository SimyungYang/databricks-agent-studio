import { describe, expect, it } from 'vitest'
import { compactNum, filterQuery, judgeVars, lines, pct, rateTone, secs, spanBar, valueOk } from './util'

describe('observe helpers', () => {
  it('builds a stable query string without empty filters', () => {
    expect(filterQuery({})).toBe('')
    expect(filterQuery({ status: 'ERROR', q: ' ', feedback: 'down', since_h: '24' })).toBe('?feedback=down&since_h=24&status=ERROR')
  })
  it('formats durations and counts', () => {
    expect(secs(null)).toBe('—')
    expect(secs(450)).toBe('450ms')
    expect(secs(1500)).toBe('1.5초')
    expect(secs(65081)).toBe('65초')
    expect(compactNum(118026)).toBe('118.0k')
    expect(compactNum(1922001)).toBe('1.9M')
    expect(compactNum(12)).toBe('12')
  })
  it('judges assessment values like the server', () => {
    expect(valueOk('yes')).toBe(true)
    expect(valueOk('no')).toBe(false)
    expect(valueOk(0.7)).toBe(true)
    expect(valueOk('0.2')).toBe(false)
    expect(valueOk('maybe')).toBe(null)
    expect(valueOk(undefined)).toBe(null)
  })
  it('colours pass rates against the threshold', () => {
    expect(pct(0.5)).toBe('50%')
    expect(pct(null)).toBe('—')
    expect(rateTone(0.9)).toBe('ok')
    expect(rateTone(0.65)).toBe('warn')
    expect(rateTone(0.2)).toBe('err')
    expect(rateTone(undefined)).toBe('info')
  })
  it('places span bars inside the root', () => {
    expect(spanBar({ id: 'a', depth: 0, start_ms: 0, ms: 1000, name: 'r', type: 'AGENT' }, 1000)).toEqual({ left: 0, width: 100 })
    const b = spanBar({ id: 'b', depth: 1, start_ms: 900, ms: 500, name: 'm', type: 'CHAT_MODEL' }, 1000)
    expect(b.left).toBe(90)
    expect(b.width).toBe(10)
  })
  it('parses list text and judge variables', () => {
    expect(lines(' a \n\n b')).toEqual(['a', 'b'])
    expect(judgeVars('{{ outputs }} vs {{expectations}} and {{ outputs }}')).toEqual(['outputs', 'expectations'])
  })
})
