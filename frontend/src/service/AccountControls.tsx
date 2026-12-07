import { useRef, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { errorText } from "./api";
import { useSession } from "./SessionProvider";
import "./AccountControls.css";

export function AccountControls() {
  const session = useSession();
  const location = useLocation();
  const navigate = useNavigate();
  const pending = useRef(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function leave(destination?: string) {
    if (pending.current) return;
    pending.current = true;
    setBusy(true);
    setError("");
    try {
      await session.logout();
      if (destination) navigate(destination, { replace: true, state: null });
    } catch (failure) {
      setError(errorText(failure));
    } finally {
      pending.current = false;
      setBusy(false);
    }
  }

  const admin = session.identity?.kind === "ADMIN";
  return (
    <div className="account-controls" aria-label="계정 메뉴">
      {session.status === "authenticated" && session.identity ? (
        <>
          <span className="account-kind">{admin ? "관리자 계정" : "일반 회원 계정"}</span>
          <button className="back-button account-switch-button" type="button" disabled={busy}
            onClick={() => void leave(admin ? "/login" : "/admin/login")}>
            {admin ? "일반 계정으로 전환" : "관리자 계정으로 전환"}
          </button>
          <button className="back-button" type="button" disabled={busy} onClick={() => void leave()}>
            {busy ? "로그아웃 중…" : "로그아웃"}
          </button>
        </>
      ) : session.status === "guest" ? (
        <>
          <Link className="back-button" to="/login" state={{ from: location.pathname + location.search }}>로그인</Link>
          <Link className="back-button account-admin-entry" to="/admin/login"
            state={{ from: location.pathname + location.search }}>관리자 로그인</Link>
        </>
      ) : session.status === "checking" ? (
        <span className="account-kind" role="status">{busy ? "계정 전환 중…" : "계정 확인 중…"}</span>
      ) : (
        <button className="back-button" type="button" disabled={busy}
          onClick={() => void session.refresh()}>계정 다시 확인</button>
      )}
      {error && <p className="account-action-error" role="alert">{error}</p>}
    </div>
  );
}
