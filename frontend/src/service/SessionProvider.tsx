import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { ApiError, serviceApi, type Identity } from "./api";
type State = {
  status: "checking" | "guest" | "authenticated" | "unavailable";
  identity: Identity | null;
  generation: number;
};
type Session = State & {
  refresh: () => Promise<void>;
  login: (login: string, password: string, admin?: boolean) => Promise<void>;
  logout: () => Promise<void>;
};
export const ServiceSessionContext = createContext<Session | null>(null);
export function SessionProvider({ children }: { children: ReactNode }) {
  const epoch = useRef(0),
    channel = useRef<BroadcastChannel | null>(null);
  const verification = useRef(0);
  const mutations = useRef(Promise.resolve());
  const pendingMutations = useRef(0);
  const [state, setState] = useState<State>({
    status: "checking",
    identity: null,
    generation: 0,
  });
  const current = useRef(state);
  const publish = useCallback((next: State) => {
    current.current = next;
    setState(next);
  }, []);
  const clear = useCallback((notify = true) => {
    const generation = ++epoch.current;
    publish({ status: "checking", identity: null, generation });
    if (notify) window.dispatchEvent(new Event("youtopia-auth-changing"));
    return generation;
  }, [publish]);
  const verify = useCallback(async (background = false, clearedGeneration?: number) => {
    if (pendingMutations.current > 0) return;
    const previous = current.current;
    const preserve = background && previous.status === "authenticated";
    const generation = clearedGeneration ?? (preserve ? epoch.current : clear(false));
    const request = ++verification.current;
    try {
      const identity = await serviceApi.me();
      if (generation !== epoch.current || request !== verification.current) return;
      if (preserve && sameIdentity(previous.identity, identity)) return;
      publish({ status: "authenticated", identity, generation: preserve ? clear() : generation });
    } catch (e) {
      if (generation === epoch.current && request === verification.current)
        publish({
          status:
            e instanceof ApiError && e.status === 401 ? "guest" : "unavailable",
          identity: null,
          generation: preserve ? clear() : generation,
        });
    }
  }, [clear, publish]);
  const refresh = useCallback(() => verify(), [verify]);
  useEffect(() => {
    void refresh();
    const changed = () => {
      const generation = clear();
      // A cross-tab cookie change invalidates UI now; verify after local cookies settle.
      void mutations.current.then(() => {
        if (generation === epoch.current) return verify(false, generation);
      });
    };
    const focused = () => { void verify(true); };
    window.addEventListener("youtopia-session-changed", changed);
    window.addEventListener("focus", focused);
    if (typeof BroadcastChannel !== "undefined") {
      channel.current = new BroadcastChannel("youtopia-session");
      channel.current.onmessage = changed;
    }
    return () => {
      ++epoch.current;
      window.removeEventListener("youtopia-session-changed", changed);
      window.removeEventListener("focus", focused);
      channel.current?.close();
      channel.current = null;
    };
  }, [clear, refresh, verify]);
  // Serialize cookie-changing requests, and invalidate responses at intent time.
  // Focus/refresh must not cancel an in-flight login or observe an older cookie.
  function mutate(operation: () => Promise<Identity | null>) {
    ++pendingMutations.current;
    const generation = clear();
    const result = mutations.current.then(async () => {
      try {
        const identity = await operation();
        if (generation === epoch.current) {
          publish({ status: identity ? "authenticated" : "guest", identity, generation });
        }
        channel.current?.postMessage("changed");
      } catch (error) {
        if (generation === epoch.current) {
          publish({ status: "unavailable", identity: null, generation });
        }
        throw error;
      } finally {
        --pendingMutations.current;
      }
    });
    // A failed operation must not prevent a later logout/login from running.
    mutations.current = result.catch(() => {});
    return result;
  }
  function login(login: string, password: string, admin = false) {
    return mutate(() => serviceApi.login(login, password, admin));
  }
  function logout() {
    return mutate(async () => { await serviceApi.logout(); return null; });
  }
  return (
    <ServiceSessionContext.Provider
      value={{ ...state, refresh, login, logout }}
    >
      {children}
    </ServiceSessionContext.Provider>
  );
}
function sameIdentity(previous: Identity | null, next: Identity) {
  return previous?.id === next.id && previous.kind === next.kind
    && previous.emailVerified === next.emailVerified && previous.authVersion === next.authVersion
    && previous.adminGeneration === next.adminGeneration;
}
export function useSession() {
  const value = useContext(ServiceSessionContext);
  if (!value) throw new Error("Service session provider required");
  return value;
}
