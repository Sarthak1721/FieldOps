import { Navigate, Route, Routes } from 'react-router-dom'

import LoginPage from './features/auth/LoginPage'
import { AppLayout } from './components/AppLayout'
import { ProtectedRoute } from './routes/ProtectedRoute'

/**
 * Route table. Phase 7B fills in the real screens; for now the protected
 * area proves the auth flow end to end.
 */
export default function App() {
  return (
    <Routes>
      <Route path="/login" element={<LoginPage />} />

      <Route element={<ProtectedRoute />}>
        <Route element={<AppLayout />}>
          <Route path="/" element={<Placeholder title="Assets" />} />
          <Route path="/ask" element={<Placeholder title="Ask" />} />
        </Route>
      </Route>

      {/* Unknown paths go home rather than showing a blank screen. */}
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  )
}

function Placeholder({ title }: { title: string }) {
  return (
    <div>
      <h1 className="text-xl font-semibold text-slate-900">{title}</h1>
      <p className="mt-2 text-sm text-slate-600">Built in Phase 7B.</p>
    </div>
  )
}
