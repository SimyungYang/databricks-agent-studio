import { create } from 'zustand'

// v1 project filter (kept for reused v1 pages). Guarded so modules can be imported outside a browser (vitest).
const ls = typeof localStorage !== 'undefined' ? localStorage : null

interface ProjectState { key: string | null; set: (k: string | null) => void }
export const useProject = create<ProjectState>((set) => ({
  key: ls?.getItem('as.project') ?? null,
  set: (k) => {
    if (k) ls?.setItem('as.project', k)
    else ls?.removeItem('as.project')
    set({ key: k })
  },
}))
