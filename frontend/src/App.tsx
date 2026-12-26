import { Navigate, Route, Routes } from 'react-router'

import LoginPage from './features/auth/LoginPage'
import { AppLayout } from './components/AppLayout'
import { ProtectedRoute, RoleRoute } from './routes/ProtectedRoute'
import AskPage from './features/ask/AskPage'
import GuidePage from './features/guides/GuidePage'
import IncidentDetailPage from './features/incidents/IncidentDetailPage'
import IncidentFormPage from './features/incidents/IncidentFormPage'
import IncidentListPage from './features/incidents/IncidentListPage'
import ServiceDetailPage from './features/services/ServiceDetailPage'
import ServiceFormPage from './features/services/ServiceFormPage'
import ServiceListPage from './features/services/ServiceListPage'

/**
 * Route table.
 *
 * NOTE THE ORDER OF /services/new AND /services/:serviceId. React Router ranks
 * routes by specificity rather than by declaration order, so a static segment
 * wins over a dynamic one and "new" is not parsed as an id. That is worth
 * knowing rather than relying on: under a router that matched in order, this
 * would try to load service "new", the request would 422 on `ge=1`, and the
 * create page would be unreachable for a reason nobody would guess from the
 * symptom.
 *
 * RoleRoute wraps the screens that change a service. It controls what RENDERS
 * and is not security — require_role on the backend is. It exists so an
 * engineer following a stale link sees an explanation instead of a form that
 * 403s on submit after they have filled it in. Nothing about incidents is
 * wrapped: reporting an outage and ending one is everybody's job.
 */
export default function App() {
  return (
    <Routes>
      <Route path="/login" element={<LoginPage />} />

      <Route element={<ProtectedRoute />}>
        <Route element={<AppLayout />}>
          <Route path="/" element={<IncidentListPage />} />
          <Route path="/incidents/new" element={<IncidentFormPage />} />
          <Route path="/incidents/:incidentId" element={<IncidentDetailPage />} />

          <Route path="/services" element={<ServiceListPage />} />
          <Route element={<RoleRoute allow={['lead', 'admin']} />}>
            <Route path="/services/new" element={<ServiceFormPage />} />
            <Route path="/services/:serviceId/edit" element={<ServiceFormPage />} />
          </Route>

          <Route path="/services/:serviceId" element={<ServiceDetailPage />} />
          <Route path="/guides/:guideId" element={<GuidePage />} />
          <Route path="/ask" element={<AskPage />} />
        </Route>
      </Route>

      {/* Unknown paths go home rather than showing a blank screen. */}
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  )
}
