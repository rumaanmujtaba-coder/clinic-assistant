import { Navigate, Route, Routes } from "react-router";
import { useAuth } from "./auth/AuthProvider";
import { RequireArea } from "./auth/RequireArea";
import { homePath } from "./auth/roles";
import { ThemeProvider } from "./theme/ThemeProvider";
import { PatientLayout } from "./layouts/PatientLayout";
import { StaffLayout } from "./layouts/StaffLayout";
import { LoginPage } from "./pages/LoginPage";
import { NotFound } from "./pages/NotFound";
import { Placeholder } from "./pages/Placeholder";
import { ChatPage } from "./pages/patient/ChatPage";
import { ComponentsGallery } from "./pages/staff/ComponentsGallery";

function Home() {
  const { status, user } = useAuth();
  if (status === "loading") return null;
  return <Navigate to={user ? homePath(user.role) : "/login"} replace />;
}

export function AppRoutes() {
  return (
    <Routes>
      <Route path="/" element={<Home />} />
      <Route path="/login" element={<LoginPage />} />

      <Route element={<RequireArea area="patient" />}>
        <Route path="/patient" element={<PatientLayout />}>
          <Route index element={<Navigate to="chat" replace />} />
          <Route path="chat" element={<ChatPage />} />
          <Route path="booking" element={<Placeholder title="page.patient.booking.title" body="page.patient.booking.body" />} />
        </Route>
      </Route>

      <Route element={<RequireArea area="frontdesk" />}>
        <Route path="/staff/frontdesk" element={<StaffLayout area="frontdesk" />}>
          <Route index element={<Navigate to="queue" replace />} />
          <Route path="queue" element={<Placeholder title="page.frontdesk.queue.title" body="page.frontdesk.queue.body" />} />
          <Route path="callbacks" element={<Placeholder title="page.frontdesk.callbacks.title" body="page.frontdesk.callbacks.body" />} />
          <Route path="outbox" element={<Placeholder title="page.frontdesk.outbox.title" body="page.frontdesk.outbox.body" />} />
        </Route>
      </Route>

      <Route element={<RequireArea area="clinician" />}>
        <Route path="/staff/clinician" element={<StaffLayout area="clinician" />}>
          <Route index element={<Navigate to="reviews" replace />} />
          <Route path="reviews" element={<Placeholder title="page.clinician.reviews.title" body="page.clinician.reviews.body" />} />
          <Route path="escalations" element={<Placeholder title="page.clinician.escalations.title" body="page.clinician.escalations.body" />} />
          <Route path="patients" element={<Placeholder title="page.clinician.patients.title" body="page.clinician.patients.body" />} />
        </Route>
      </Route>

      <Route element={<RequireArea area="admin" />}>
        <Route path="/staff/admin" element={<StaffLayout area="admin" />}>
          <Route index element={<Navigate to="health" replace />} />
          <Route path="health" element={<Placeholder title="page.admin.health.title" body="page.admin.health.body" />} />
          <Route path="quality" element={<Placeholder title="page.admin.quality.title" body="page.admin.quality.body" />} />
          <Route path="audit" element={<Placeholder title="page.admin.audit.title" body="page.admin.audit.body" />} />
          <Route path="templates" element={<Placeholder title="page.admin.templates.title" body="page.admin.templates.body" />} />
        </Route>
      </Route>

      <Route element={<RequireArea area="components" />}>
        <Route path="/staff/components" element={<StaffLayout area="components" />}>
          <Route index element={<ComponentsGallery />} />
        </Route>
      </Route>

      <Route path="*" element={<NotFound />} />
    </Routes>
  );
}

// Theme preference is per user: the provider re-keys on the signed-in user's id.
export function App() {
  const { user } = useAuth();
  return (
    <ThemeProvider userId={user?.id ?? null}>
      <AppRoutes />
    </ThemeProvider>
  );
}
