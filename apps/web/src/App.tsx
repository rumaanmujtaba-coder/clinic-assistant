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
import { CallPage } from "./pages/patient/CallPage";
import { TriagePage } from "./pages/clinician/TriagePage";
import { QaPage } from "./pages/clinician/QaPage";
import { EscalationsPage } from "./pages/clinician/EscalationsPage";
import { ReviewsPage } from "./pages/clinician/ReviewsPage";
import { ComponentsGallery } from "./pages/staff/ComponentsGallery";
import { PublicPatientLayout } from "./layouts/PublicPatientLayout";
import { FindSlotPage } from "./pages/book/FindSlotPage";
import { AppointmentsPage } from "./pages/book/AppointmentsPage";
import { WaitlistPage } from "./pages/book/WaitlistPage";
import { DeskHomePage } from "./pages/frontdesk/DeskHomePage";
import { ClinicalHomePage } from "./pages/clinician/ClinicalHomePage";
import { AdminHomePage } from "./pages/admin/AdminHomePage";
import { QueuePage } from "./pages/frontdesk/QueuePage";
import { ConversationsPage } from "./pages/frontdesk/ConversationsPage";
import { SchedulePage } from "./pages/frontdesk/SchedulePage";
import { FdWaitlistPage } from "./pages/frontdesk/FdWaitlistPage";
import { OutboxPage } from "./pages/frontdesk/OutboxPage";
import { MessagesPage } from "./pages/frontdesk/MessagesPage";
import { CallbacksPage } from "./pages/frontdesk/CallbacksPage";
import { PatientLookupPage } from "./pages/frontdesk/PatientLookupPage";
import { OperationsPage } from "./pages/admin/OperationsPage";
import { QualityPage } from "./pages/admin/QualityPage";
import { HealthPage } from "./pages/admin/HealthPage";

// Nurses start on Triage, clinicians on the review queue (D-3, ADR 0039 §3).
function ClinicianIndex() {
  const { user } = useAuth();
  return <Navigate to={user ? homePath(user.role) : "/login"} replace />;
}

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

      {/* Public web booking: no staff or patient account; identity is verified per action. */}
      <Route path="/book" element={<PublicPatientLayout />}>
        <Route index element={<FindSlotPage />} />
        <Route path="appointments" element={<AppointmentsPage />} />
        <Route path="waitlist" element={<WaitlistPage />} />
        <Route path="chat" element={<ChatPage />} />
      </Route>
      <Route path="/call" element={<PublicPatientLayout />}>
        <Route index element={<CallPage />} />
      </Route>
      <Route path="/patient/booking" element={<Navigate to="/book" replace />} />

      <Route element={<RequireArea area="patient" />}>
        <Route path="/patient" element={<PatientLayout />}>
          <Route index element={<Navigate to="chat" replace />} />
          <Route path="chat" element={<ChatPage withSession />} />
        </Route>
      </Route>

      <Route element={<RequireArea area="frontdesk" />}>
        <Route path="/staff/frontdesk" element={<StaffLayout area="frontdesk" />}>
          <Route index element={<Navigate to="queue" replace />} />
          <Route path="home" element={<DeskHomePage />} />
          <Route path="queue" element={<QueuePage />} />
          <Route path="conversations" element={<ConversationsPage />} />
          <Route path="schedule" element={<SchedulePage />} />
          <Route path="waitlist" element={<FdWaitlistPage />} />
          <Route path="outbox" element={<OutboxPage />} />
          <Route path="messages" element={<MessagesPage />} />
          <Route path="callbacks" element={<CallbacksPage />} />
          <Route path="patients" element={<PatientLookupPage />} />
        </Route>
      </Route>

      <Route element={<RequireArea area="clinician" />}>
        <Route path="/staff/clinician" element={<StaffLayout area="clinician" />}>
          <Route index element={<ClinicianIndex />} />
          <Route path="home" element={<ClinicalHomePage />} />
          <Route path="reviews" element={<ReviewsPage />} />
          <Route path="triage" element={<TriagePage />} />
          <Route path="qa" element={<QaPage />} />
          <Route path="escalations" element={<EscalationsPage />} />
          {/* The "Patients" placeholder is gone from the menu; its old link opens "Ask the record". */}
          <Route path="patients" element={<Navigate to="/staff/clinician/qa" replace />} />
        </Route>
      </Route>

      <Route element={<RequireArea area="admin" />}>
        <Route path="/staff/admin" element={<StaffLayout area="admin" />}>
          <Route index element={<Navigate to="health" replace />} />
          <Route path="home" element={<AdminHomePage />} />
          <Route path="operations" element={<OperationsPage />} />
          <Route path="health" element={<HealthPage />} />
          <Route path="quality" element={<QualityPage />} />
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
