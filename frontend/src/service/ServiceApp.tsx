import { useEffect, useRef, useState } from "react";
import {
  BrowserRouter,
  Link,
  Navigate,
  Outlet,
  Route,
  Routes,
  useLocation,
  useNavigate,
} from "react-router-dom";
import { AppShell } from "../layouts/AppShell";
import { LoginPage } from "../pages/auth/LoginPage";
import { ThemeProvider } from "../theme/ThemeProvider";
import { SessionProvider, useSession } from "./SessionProvider";
import { ApiError, type Identity } from "./api";
import { StatePanel } from "./components";
import { GameListPage, GameDetailPage, SteamGamePage } from "./GamePages";
import { DashboardPage } from "./DashboardPage";
import { SteamChartsPage, YoutubePage } from "./ChartPages";
import { SettingsPage } from "./SettingsPage";
import { AdminDashboard, AdminMemberDirectory, AdminMembers, AdminMember } from "./AdminPages";
import { AdminSecurityPage } from "./AdminSecurityPage";
import { ChatPreparation } from "./ChatPreparation";
import { ChatHistoryProvider } from "./ChatHistory";
import { UserActivity } from "./Activity";
import { GameAnalysisPage } from "./GameAnalysisPages";
import { ReviewInsightsPage } from "./ReviewInsightsPage";
import { MarketInsightsPage } from "./MarketInsightsPage";
import { RouteScroll } from "./RouteScroll";
import { navigationState } from "./insightNavigation";
import "./LoginRealmGate.css";
function loginDestination(kind: Identity["kind"], from: unknown) {
  const home = kind === "ADMIN" ? "/admin" : "/dashboard";
  if (typeof from !== "string" || !from.startsWith("/") || from.startsWith("//") || /[\\\u0000-\u0020\u007f]/.test(from)) return home;
  let path: string;
  try { path = decodeURIComponent(from.split(/[?#]/, 1)[0]); }
  catch { return home; }
  // Only registered destinations are eligible. Decode the path before checking
  // so encoded separators/dot segments cannot cross the account-realm boundary.
  const publicPage = /^\/(?:dashboard|review-insights|market-insights|games(?:\/steam:[1-9][0-9]{0,9}(?:\/(?:steam|youtube|reactions|keywords|events))?)?|charts\/(?:steam|youtube))\/?$/.test(path);
  const memberPage = kind === "USER" && /^\/settings\/?$/.test(path);
  const adminPage = kind === "ADMIN" && /^\/admin(?:\/(?:analytics|security|(?:users|members)(?:\/[A-Za-z0-9_-]+)?))?\/?$/.test(path);
  return publicPage || memberPage || adminPage ? from : home;
}
function Login({
  admin = false,
  signup = false,
}: {
  admin?: boolean;
  signup?: boolean;
}) {
  const session = useSession(),
    navigate = useNavigate(),
    location = useLocation();
  const target = admin ? "ADMIN" : "USER";
  const opposite = !signup && session.status === "authenticated" && session.identity !== null && session.identity.kind !== target;
  const [gateKind, setGateKind] = useState<Identity["kind"] | null>(null);
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState(false);
  const [securityPending, setSecurityPending] = useState(admin && location.state?.securityRecheck === true);
  const pending = useRef(false), operation = useRef(0), formOpened = useRef(false);
  const securityChecked = useRef(false);
  const mounted = useRef(false);
  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; ++operation.current; };
  }, []);
  useEffect(() => {
    if (admin && location.state?.securityRecheck === true && !securityChecked.current) {
      securityChecked.current = true;
      setSecurityPending(true);
      const settled = () => { if (mounted.current) setSecurityPending(false); };
      void session.refresh().then(settled, settled);
      return;
    }
    // Effect replay must not redirect with the identity from before revalidation.
    if (securityPending) return;
    if (opposite && session.identity) {
      setGateKind(session.identity.kind);
      return;
    }
    if (session.status === "guest" && !busy) {
      setGateKind(null); setFailure(false);
    }
    if (session.status === "authenticated" && session.identity && !busy) {
      navigate(loginDestination(session.identity.kind, location.state?.from), {
        replace: true,
        state: navigationState(location.state?.loginReturnState),
      });
    }
  }, [opposite, busy, securityPending, session.status, session.identity?.id, session.identity?.kind, location.state, navigate]);
  async function switchRealm() {
    if (pending.current || !opposite || !session.identity) return;
    pending.current = true;
    const request = ++operation.current;
    setGateKind(session.identity.kind);
    setBusy(true); setFailure(false);
    try {
      await session.logout();
    } catch {
      if (request !== operation.current) return;
      setFailure(true);
      // A failed logout response is ambiguous; confirm cookies before showing a form.
      await session.refresh();
    } finally {
      if (request === operation.current) {
        pending.current = false; setBusy(false);
      }
    }
  }
  async function recheck() {
    if (pending.current) return;
    pending.current = true;
    const request = ++operation.current;
    setBusy(true);
    try { await session.refresh(); }
    finally {
      if (request === operation.current) {
        pending.current = false; setBusy(false);
      }
    }
  }
  const showGate = busy || opposite || (gateKind !== null && session.status !== "guest");
  if (securityPending) return <StatePanel loading />;
  if (showGate) {
    const currentKind = session.identity?.kind ?? gateKind;
    return <main className="realm-gate">
      <section className="realm-gate-card" aria-labelledby="realm-login-title" aria-busy={busy}>
        <h1 id="realm-login-title">{admin ? "관리자 로그인으로 전환" : "일반 회원 로그인으로 전환"}</h1>
        <p>현재 {currentKind === "ADMIN" ? "관리자" : "일반 회원"} 계정으로 로그인되어 있습니다.</p>
        <p>기존 세션을 종료한 뒤 새 계정 정보를 입력해 주세요.</p>
        {(failure || session.status === "unavailable") && <p role="alert">로그아웃 또는 세션 확인을 완료하지 못했습니다. 세션을 다시 확인해 주세요.</p>}
        {busy && <p role="status">로그아웃과 세션 상태를 확인하고 있습니다.</p>}
        <div className="realm-gate-actions"><button type="button" disabled={busy || !opposite} onClick={() => { void switchRealm(); }}>
          {admin ? "로그아웃 후 관리자 로그인" : "로그아웃 후 일반 회원 로그인"}
        </button>
        {(failure || session.status === "unavailable") && <button type="button" disabled={busy} onClick={() => { void recheck(); }}>세션 다시 확인</button>}
        <button type="button" disabled={busy} onClick={() => { navigate(currentKind === "ADMIN" ? "/admin" : "/dashboard", { replace: true }); }}>현재 계정으로 계속하기</button></div>
        <Link to="/games">로그인 없이 게임 목록 보기</Link>
      </section>
    </main>;
  }
  if (session.status === "authenticated" || session.status === "checking" && !formOpened.current) return <StatePanel loading />;
  if (session.status === "unavailable" && !formOpened.current) return <main className="realm-gate">
    <section className="realm-gate-card" aria-labelledby="session-check-title">
      <h1 id="session-check-title">로그인 상태 확인</h1>
      <p role="alert">로그인 상태를 확인하지 못했습니다. 서버 연결을 확인한 뒤 다시 시도해 주세요.</p>
      <div className="realm-gate-actions"><button type="button" onClick={() => { void session.refresh(); }}>세션 다시 확인</button></div>
      <Link to="/games">로그인 없이 게임 목록 보기</Link>
    </section>
  </main>;
  formOpened.current = true;
  return (
    <>
      {admin && location.state?.passwordChanged === true && <p className="service-login-status" role="status">비밀번호를 변경했습니다. 새 비밀번호로 다시 로그인해 주세요.</p>}
      <LoginPage key={admin ? "admin" : signup ? "signup" : "user"} service admin={admin} signup={signup} />
      {session.status === "unavailable" && (
        <p className="service-login-status" role="alert">
          세션 상태를 확인하지 못했습니다. 서버 연결을 확인하고 다시 시도해
          주세요.
        </p>
      )}
    </>
  );
}
function PublicShell(){const location=useLocation();return <><AppShell service/>{!/^\/(?:review-insights|market-insights)\/?$/.test(location.pathname)&&<ChatPreparation/>}</>;}
function Guard() {
  const session = useSession(),
    location = useLocation();
  if (session.status === "checking") return <StatePanel loading />;
  if (session.status === "unavailable")
    return (
      <><StatePanel
        error={new ApiError(503, "SERVICE_UNAVAILABLE")}
        retry={() => {
          void session.refresh();
        }}
      /><p><Link to="/games">게임 목록으로 돌아가기</Link></p></>
    );
  if (session.status === "guest")
    return (
      <Navigate
        to="/login"
        replace
        state={{ from: location.pathname + location.search }}
      />
    );
  if (session.identity?.kind !== "USER")
    return (
      <main>
        <h1>접근 권한이 없습니다.</h1>
        <Link to="/admin">관리자 화면</Link>
      </main>
    );
  return <Outlet />;
}
function AdminGuard() {
  const session = useSession();
  const location=useLocation();
  if (session.status === "checking") return <StatePanel loading />;
  if (session.status === "guest") return <Navigate to="/admin/login" replace state={{from:location.pathname+location.search}} />;
  if (session.status === "unavailable")
    return (
      <><StatePanel
        error={new ApiError(503, "SERVICE_UNAVAILABLE")}
        retry={() => {
          void session.refresh();
        }}
      /><p><Link to="/games">게임 목록으로 돌아가기</Link></p></>
    );
  if (session.identity?.kind !== "ADMIN")
    return (
      <main>
        <h1>접근 권한이 없습니다.</h1>
        <Link to="/games">게임 탐색</Link>
      </main>
    );
  return <Outlet />;
}
export function ServiceApp() {
  return (
    <BrowserRouter>
      <SessionProvider>
        <ChatHistoryProvider>
        <ThemeProvider>
          <UserActivity />
          <RouteScroll />
          <Routes>
            <Route path="/login" element={<Login key="user" />} />
            <Route path="/signup" element={<Login key="signup" signup />} />
            <Route path="/admin/login" element={<Login key="admin" admin />} />
              <Route element={<PublicShell />}>
                <Route index element={<Navigate to="/dashboard" replace />} />
                <Route path="/dashboard" element={<DashboardPage />} />
                <Route path="/games" element={<GameListPage />} />
                <Route path="/review-insights" element={<ReviewInsightsPage />} />
                <Route path="/market-insights" element={<MarketInsightsPage />} />
                <Route path="/games/:gameId" element={<GameDetailPage />} />
                <Route
                  path="/games/:gameId/steam"
                  element={<SteamGamePage />}
                />
                <Route
                  path="/games/:gameId/youtube"
                  element={<YoutubePage />}
                />
                <Route path="/charts/steam" element={<SteamChartsPage />} />
                <Route path="/games/:gameId/reactions" element={<GameAnalysisPage kind="reactions" />} />
                <Route path="/games/:gameId/keywords" element={<GameAnalysisPage kind="keywords" />} />
                <Route path="/games/:gameId/events" element={<GameAnalysisPage kind="events" />} />
                <Route path="/charts/youtube" element={<YoutubePage />} />
                <Route element={<Guard />}>
                  <Route path="/settings" element={<SettingsPage />} />
                </Route>
              </Route>
            <Route element={<AdminGuard />}>
              <Route element={<AppShell service admin />}>
                <Route path="/admin" element={<AdminDashboard />} />
                <Route path="/admin/security" element={<AdminSecurityPage />} />
                {["/admin/users", "/admin/members"].map((path) => (
                  <Route key={path} path={path} element={<AdminMemberDirectory />}>
                    <Route index element={<AdminMembers />} />
                    <Route path=":id" element={<AdminMember />} />
                  </Route>
                ))}
                <Route path="/admin/analytics" element={<AdminDashboard />} />
              </Route>
            </Route>
            <Route
              path="*"
              element={
                <main>
                  <h1>페이지를 찾을 수 없습니다.</h1>
                  <Link to="/games">게임 탐색</Link>
                </main>
              }
            />
          </Routes>
        </ThemeProvider>
        </ChatHistoryProvider>
      </SessionProvider>
    </BrowserRouter>
  );
}
