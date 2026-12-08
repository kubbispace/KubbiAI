import { lazy, type ReactNode, Suspense } from "react";
import { Navigate, Route, Routes } from "react-router-dom";
import { LoadingRows } from "./components/QueryState";
import { AppShell } from "./layout/AppShell";
import { HomePage } from "./pages/HomePage";
import { NotFoundPage } from "./pages/NotFoundPage";

// Route-level code splitting keeps the first load small; each page is its own chunk.
const InboxPage = lazy(() => import("./pages/InboxPage").then((m) => ({ default: m.InboxPage })));
const PipelineRedirect = lazy(() => import("./pages/work/redirects").then((m) => ({ default: m.PipelineRedirect })));
const CardRedirect = lazy(() => import("./pages/work/redirects").then((m) => ({ default: m.CardRedirect })));
const NewItemRoute = lazy(() => import("./pages/work/redirects").then((m) => ({ default: m.NewItemRoute })));
const AgentsPage = lazy(() => import("./pages/AgentsPage").then((m) => ({ default: m.AgentsPage })));
const HeartbeatsPage = lazy(() => import("./pages/HeartbeatsPage").then((m) => ({ default: m.HeartbeatsPage })));
const ConversationWindow = lazy(() => import("./pages/work/conversation/ConversationWindow").then((m) => ({ default: m.ConversationWindow })));
const ConnectorsPage = lazy(() => import("./pages/ConnectorsPage").then((m) => ({ default: m.ConnectorsPage })));
const ConnectorDetailPage = lazy(() => import("./pages/ConnectorDetailPage").then((m) => ({ default: m.ConnectorDetailPage })));
const ProductsPage = lazy(() => import("./pages/ProductsPage").then((m) => ({ default: m.ProductsPage })));
const ChatPage = lazy(() => import("./pages/chat/ChatPage").then((m) => ({ default: m.ChatPage })));
const DashboardsPage = lazy(() => import("./pages/dashboards/DashboardsPage").then((m) => ({ default: m.DashboardsPage })));
const DashboardPage = lazy(() => import("./pages/dashboards/DashboardPage").then((m) => ({ default: m.DashboardPage })));
const OrgChartPage = lazy(() => import("./pages/OrgChartPage").then((m) => ({ default: m.OrgChartPage })));
const IntegrationsPage = lazy(() => import("./pages/IntegrationsPage").then((m) => ({ default: m.IntegrationsPage })));
const LibraryPage = lazy(() => import("./pages/library/LibraryPage").then((m) => ({ default: m.LibraryPage })));
const ResourcePage = lazy(() => import("./pages/library/ResourcePage").then((m) => ({ default: m.ResourcePage })));
const SkillsPage = lazy(() => import("./pages/skills/SkillsPage").then((m) => ({ default: m.SkillsPage })));
const MemoryPage = lazy(() => import("./pages/memory/MemoryPage").then((m) => ({ default: m.MemoryPage })));
const WorkHome = lazy(() => import("./pages/work/WorkPage").then((m) => ({ default: m.WorkHome })));
const WorkPage = lazy(() => import("./pages/work/WorkPage").then((m) => ({ default: m.WorkPage })));
const RequestsHome = lazy(() => import("./pages/work/RequestPage").then((m) => ({ default: m.RequestsHome })));
const RequestFormPage = lazy(() => import("./pages/work/RequestPage").then((m) => ({ default: m.RequestFormPage })));
const ItemPage = lazy(() => import("./pages/work/ItemPage").then((m) => ({ default: m.ItemPage })));
const NetworkPage = lazy(() => import("./pages/network/NetworkPage").then((m) => ({ default: m.NetworkPage })));
const EnvironmentsPage = lazy(() => import("./pages/environments/EnvironmentsPage").then((m) => ({ default: m.EnvironmentsPage })));
const SecuritySurfacePage = lazy(() => import("./pages/security/SecuritySurfacePage").then((m) => ({ default: m.SecuritySurfacePage })));
const ModelsPage = lazy(() => import("./pages/models/ModelsPage").then((m) => ({ default: m.ModelsPage })));
const PreferencesPage = lazy(() => import("./pages/PreferencesPage").then((m) => ({ default: m.PreferencesPage })));
const OnboardingPage = lazy(() => import("./pages/OnboardingPage").then((m) => ({ default: m.OnboardingPage })));

function Page({ children }: { children: ReactNode }) {
  return (
    <Suspense
      fallback={
        <div className="px-6 py-6">
          <LoadingRows />
        </div>
      }
    >
      {children}
    </Suspense>
  );
}

export function App() {
  return (
    <Routes>
      <Route path="boas-vindas" element={<Page><OnboardingPage /></Page>} />
      {/* The chat in a window of its own (pop-out), without the app's chrome. */}
      <Route path="conversa/:key" element={<Page><ConversationWindow /></Page>} />
      <Route element={<AppShell />}>
        <Route index element={<HomePage />} />
        <Route path="inbox" element={<Page><InboxPage /></Page>} />
        <Route path="esteira" element={<Page><PipelineRedirect /></Page>} />
        <Route path="requisitos/novo" element={<Page><NewItemRoute /></Page>} />
        <Route path="cards/:key" element={<Page><CardRedirect /></Page>} />
        <Route path="agentes" element={<Page><AgentsPage /></Page>} />
        <Route path="superficie" element={<Page><SecuritySurfacePage /></Page>} />
        <Route path="heartbeats" element={<Page><HeartbeatsPage /></Page>} />
        <Route path="conectores" element={<Page><ConnectorsPage /></Page>} />
        <Route path="conectores/:id" element={<Page><ConnectorDetailPage /></Page>} />
        <Route path="produtos" element={<Page><ProductsPage /></Page>} />
        <Route path="times" element={<Page><ProductsPage /></Page>} />
        <Route path="integracoes" element={<Page><IntegrationsPage /></Page>} />
        <Route path="modelos" element={<Page><ModelsPage /></Page>} />
        <Route path="rede" element={<Page><NetworkPage /></Page>} />
        <Route path="ambientes" element={<Page><EnvironmentsPage /></Page>} />
        <Route path="organograma" element={<Page><OrgChartPage /></Page>} />
        <Route path="chat" element={<Page><ChatPage /></Page>} />
        <Route path="chat/:id" element={<Page><ChatPage /></Page>} />
        {/* The investigations became the Chat (ADR 0015). */}
        <Route path="investigacoes" element={<Navigate to="/chat" replace />} />
        <Route path="investigacoes/:id" element={<Navigate to="/chat" replace />} />
        <Route path="dashboards" element={<Page><DashboardsPage /></Page>} />
        <Route path="dashboards/:id" element={<Page><DashboardPage /></Page>} />
        <Route path="trabalho" element={<Page><WorkHome /></Page>} />
        <Route path="trabalho/:team" element={<Page><WorkPage /></Page>} />
        <Route path="trabalho/:team/:tab" element={<Page><WorkPage /></Page>} />
        <Route path="itens/:key" element={<Page><ItemPage /></Page>} />
        <Route path="preferencias" element={<Page><PreferencesPage /></Page>} />
        <Route path="pedidos" element={<Page><RequestsHome /></Page>} />
        <Route path="pedidos/:id" element={<Page><RequestFormPage /></Page>} />
        <Route path="biblioteca" element={<Page><LibraryPage /></Page>} />
        <Route path="biblioteca/:id" element={<Page><ResourcePage /></Page>} />
        <Route path="skills" element={<Page><SkillsPage /></Page>} />
        <Route path="memoria" element={<Page><MemoryPage /></Page>} />
        <Route path="home" element={<Navigate to="/" replace />} />
        <Route path="*" element={<NotFoundPage />} />
      </Route>
    </Routes>
  );
}
