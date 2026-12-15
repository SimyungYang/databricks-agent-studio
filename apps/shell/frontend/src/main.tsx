import React from 'react'
import ReactDOM from 'react-dom/client'
import { BrowserRouter } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { App } from './App'
// 스타일 순서 (T194S — 목업 스타일이 기본): 토큰 → 앱에만 있는 부품 → v1 호환 → 목업 styles.css 사본 → 목업 디자인 층 사본(맨 뒤, 이김)
import './shared/theme/tokens.css'
import './shared/kit/app.css'
import './shared/kit/legacy.css'
import './shared/theme/mockup/styles.css'
import './shared/theme/mockup/design.css'

const qc = new QueryClient({ defaultOptions: { queries: { retry: 1, refetchOnWindowFocus: false } } })

ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <QueryClientProvider client={qc}>
      <BrowserRouter>
        <App />
      </BrowserRouter>
    </QueryClientProvider>
  </React.StrictMode>,
)
