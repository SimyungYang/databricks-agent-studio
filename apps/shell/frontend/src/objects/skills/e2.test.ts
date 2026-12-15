// T190E2 — 스킬 가져오기 · 바로 시험 · 사용 지표 순수 함수
import { describe, expect, it } from 'vitest'
import { gitUrlOk, importStep, pctText, stripDataUrl, tryLine, uploadable, type ImportCheck } from './e2logic'

const c = (dir: string, verdict: ImportCheck['verdict'], name_taken = false) => ({ dir, verdict, name_taken }) as ImportCheck

describe('스킬 가져오기', () => {
  it('단계 번호 = 찾음 · 검사 · 올림', () => {
    expect(importStep(false, false, false)).toBe(1)
    expect(importStep(true, false, false)).toBe(2)
    expect(importStep(true, true, false)).toBe(3)
    expect(importStep(true, true, true)).toBe(4)
  })
  it('올릴 수 있는 것 = 고른 것 중 막힘 아님 · 같은 이름은 덮어쓰기 골라야', () => {
    const all = [c('a', 'pass'), c('b', 'blocked'), c('d', 'fixed', true), c('e', 'fixed')]
    expect(uploadable(all, ['a', 'b', 'd'], []).map((x) => x.dir)).toEqual(['a'])
    expect(uploadable(all, ['a', 'b', 'd', 'e'], ['d']).map((x) => x.dir)).toEqual(['a', 'd', 'e'])
  })
  it('zip data URL → base64 · git 주소 검사', () => {
    expect(stripDataUrl('data:application/zip;base64,UEsDBA==')).toBe('UEsDBA==')
    expect(stripDataUrl('UEsDBA==')).toBe('UEsDBA==')
    expect(gitUrlOk('https://github.com/anthropics/skills')).toBe(true)
    expect(gitUrlOk('http://github.com/a/b')).toBe(false)
    expect(gitUrlOk('https://github.com')).toBe(false)
  })
})

describe('바로 시험 · 지표', () => {
  it('결과 줄', () => {
    expect(tryLine({ loaded: true, ms: 3321, tokens: 1234 }, true)).toBe('스킬을 불러 씀 · 3.3초 · 1,234 토큰')
    expect(tryLine({ loaded: false, ms: 900 }, true)).toContain('스킬 안 불림')
    expect(tryLine({ ms: 2000, tokens: 0 }, false)).toBe('스킬 없이 · 2.0초')
  })
  it('만족도 표시', () => {
    expect(pctText(0.756)).toBe('76%')
    expect(pctText(null)).toBe('—')
  })
})
