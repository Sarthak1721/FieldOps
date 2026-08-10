import { Navigate, Route, Routes } from 'react-router'

import LoginPage from './features/auth/LoginPage'
import { AppLayout } from './components/AppLayout'
import { ProtectedRoute, RoleRoute } from './routes/ProtectedRoute'
import AssetDetailPage from './features/assets/AssetDetailPage'
import AssetFormPage from './features/assets/AssetFormPage'
import AssetListPage from './features/assets/AssetListPage'

/**
 * Route table.
 *
 * NOTE THE ORDER OF /assets/new AND /assets/:assetId. React Router ranks
 * routes by specificity rather than by declaration order, so a static segment
 * wins over a dynamic one and "new" is not parsed as an id. That is worth
 * knowing rather than relying on: under a router that matched in order, this
 * would try to load asset "new", the request would 422 on `ge=1`, and the
 * create page would be unreachable for a reason nobody would guess from the
 * symptom.
 *
 * RoleRoute wraps the write screens. It controls what RENDERS and is not
 * security — require_role on the backend is. It exists so a technician
 * following a stale link sees an explanation instead of a form that 403s on
 * submit after they have filled it in.
 */
export default function App() {
  return (
    <Routes>
      <Route path="/login" element={<LoginPage />} />

      <Route element={<ProtectedRoute />}>
        <Route element={<AppLayout />}>
          <Route path="/" element={<AssetListPage />} />

          <Route element={<RoleRoute allow={['supervisor', 'admin']} />}>
            <Route path="/assets/new" element={<AssetFormPage />} />
            <Route path="/assets/:assetId/edit" element={<AssetFormPage />} />
          </Route>

          <Route path="/assets/:assetId" element={<AssetDetailPage />} />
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
      <p className="mt-2 text-sm text-slate-600">Built in Phase 7C.</p>
    </div>
  )
}
