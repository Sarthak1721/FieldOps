import { QueryClientProvider } from '@tanstack/react-query'
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { BrowserRouter } from 'react-router-dom'

import App from './App'
import { AuthProvider } from './features/auth/AuthContext'
import './index.css'
import { queryClient } from './lib/queryClient'

const root = document.getElementById('root')
if (!root) {
  throw new Error('#root is missing from index.html')
}

createRoot(root).render(
  // PROVIDER ORDER MATTERS. Router is outermost because AuthContext uses
  // navigation hooks. QueryClientProvider wraps AuthProvider because auth
  // will eventually invalidate queries on logout, and a provider cannot use
  // a context declared beneath it.
  <StrictMode>
    <BrowserRouter>
      <QueryClientProvider client={queryClient}>
        <AuthProvider>
          <App />
        </AuthProvider>
      </QueryClientProvider>
    </BrowserRouter>
  </StrictMode>,
)
