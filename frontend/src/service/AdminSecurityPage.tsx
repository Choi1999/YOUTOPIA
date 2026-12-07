import { useLayoutEffect, useRef, useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router-dom";
import { ApiError, errorText, serviceApi } from "./api";
import { Frame, StatePanel } from "./components";
import { useSession } from "./SessionProvider";

type Outcome = { operationId: string; recoverUntil: null; replay: boolean };
// Java's deterministic operation UUID preserves hash bits, including version/variant bits.
const operationId = (value: unknown): value is string => typeof value === "string" && value.length === 36 &&
  /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(value);

export function AdminSecurityPage() {
  const session = useSession();
  if (session.status === "checking") return <StatePanel loading />;
  if (session.status !== "authenticated" || session.identity?.kind !== "ADMIN") return <main>
    <h1>접근 권한이 없습니다.</h1><Link to="/games">게임 탐색</Link>
  </main>;
  const owner = [session.identity.id, session.identity.authVersion, session.identity.adminGeneration, session.generation].join(":");
  return <AdminPasswordForm key={owner} owner={owner} />;
}

function AdminPasswordForm({ owner }: { owner: string }) {
  const session = useSession();
  const navigate = useNavigate();
  const form = useRef<HTMLFormElement>(null);
  const activeOwner = useRef(owner);
  activeOwner.current = owner;
  const pending = useRef<AbortController | null>(null);
  const requestKey = useRef(crypto.randomUUID());
  const [busy, setBusy] = useState(false);
  const [uncertain, setUncertain] = useState(false);
  const [message, setMessage] = useState("");
  useLayoutEffect(() => () => {
    pending.current?.abort();
    pending.current = null;
    form.current?.reset();
  }, []);

  function reauthenticate(changed = false) {
    navigate("/admin/login", { replace: true, state: { from: "/admin/security", securityRecheck: true, ...(changed ? { passwordChanged: true } : {}) } });
  }

  async function changePassword(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (pending.current || uncertain || session.identity?.kind !== "ADMIN") return;
    const inputs = new FormData(event.currentTarget);
    const currentPassword = String(inputs.get("currentPassword") ?? "");
    const newPassword = String(inputs.get("newPassword") ?? "");
    const confirmation = String(inputs.get("confirmation") ?? "");
    const length = Array.from(newPassword).length;
    if (!currentPassword || currentPassword.length > 512) {
      setMessage("현재 비밀번호를 입력해 주세요."); return;
    }
    if (length < 15 || length > 128) {
      setMessage("새 비밀번호는 15~128자로 입력해 주세요."); return;
    }
    if (newPassword !== confirmation) {
      setMessage("새 비밀번호가 서로 일치하지 않습니다."); return;
    }
    const account = session.identity.id;
    const generation = session.generation;
    const controller = new AbortController();
    pending.current = controller;
    const current = () => pending.current === controller && !controller.signal.aborted && activeOwner.current === owner &&
      session.identity?.id === account && session.generation === generation;
    setBusy(true); setMessage("");
    try {
      const outcome = await serviceApi.request<Outcome>("/api/v1/admin/auth/password", {
        method: "POST", account, signal: controller.signal,
        body: { requestKey: requestKey.current, currentPassword, newPassword },
      });
      if (!current()) return;
      if (!outcome || !operationId(outcome.operationId) || outcome.recoverUntil !== null || typeof outcome.replay !== "boolean") throw new ApiError(0, "INVALID_RESPONSE");
      form.current?.reset();
      reauthenticate(true);
    } catch (error) {
      if (!current()) return;
      const unknown = !(error instanceof ApiError) || error.status === 0 || error.status >= 500;
      if (unknown) {
        form.current?.reset();
        setUncertain(true);
        setMessage(error instanceof ApiError && error.code === "SECURITY_OPERATION_PENDING"
          ? "비밀번호 변경 후 보안 처리가 마무리되지 않았습니다. 이전 세션은 무효화되었을 수 있습니다. 세션을 확인한 뒤 다시 로그인해 주세요."
          : "비밀번호 변경 결과를 확인하지 못했습니다. 자동으로 다시 요청하지 않습니다. 세션을 확인한 뒤 다시 로그인해 주세요.");
      } else {
        setMessage(error.code === "INVALID_CREDENTIALS" ? "현재 비밀번호가 올바른지 확인해 주세요."
          : error.code === "PASSWORD_POLICY_VIOLATION" ? "새 비밀번호가 보안 기준을 충족하지 못했습니다. 다른 비밀번호를 입력해 주세요." : errorText(error));
      }
    } finally {
      if (current()) {
        pending.current = null;
        setBusy(false);
      }
    }
  }

  return <Frame title="관리자 계정 · 보안">
    <section className="trend-chart-panel">
      <h2>관리자 비밀번호 변경</h2>
      <p>현재 비밀번호를 확인한 뒤 새 비밀번호로 변경합니다. 변경하면 다른 기기를 포함한 기존 관리자 세션이 종료됩니다.</p>
      <p className="chart-caption">새 비밀번호는 15~128자입니다. 유출되었거나 사용이 제한된 비밀번호는 서버에서 거절합니다.</p>
      <form ref={form} className="dialog-form" aria-label="관리자 비밀번호 변경" aria-busy={busy} noValidate
        onChange={() => { if (!pending.current && !uncertain) { requestKey.current = crypto.randomUUID(); setMessage(""); } }}
        onSubmit={event => { void changePassword(event); }}>
        <label>현재 비밀번호<input name="currentPassword" type="password" autoComplete="current-password" maxLength={512} required disabled={busy || uncertain} /></label>
        <label>새 비밀번호 (15~128자)<input name="newPassword" type="password" autoComplete="new-password" maxLength={512} required disabled={busy || uncertain} /></label>
        <label>새 비밀번호 확인<input name="confirmation" type="password" autoComplete="new-password" maxLength={512} required disabled={busy || uncertain} /></label>
        <button className="primary-action" disabled={busy || uncertain}>관리자 비밀번호 변경</button>
      </form>
      {busy && <p role="status">비밀번호를 변경하고 있습니다.</p>}
      {message && <p role="alert">{message}</p>}
      {uncertain && <button className="back-button" type="button" onClick={() => reauthenticate()}>세션 확인 후 다시 로그인</button>}
    </section>
  </Frame>;
}
