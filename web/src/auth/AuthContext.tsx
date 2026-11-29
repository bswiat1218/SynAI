import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import type { LoginRequest, LoginResponse, SessionResponse } from "../api/contracts";
import { advanceSessionGeneration, ApiError, apiRequest, notifySessionExpired, SESSION_EXPIRED_EVENT } from "../api/client";

type AuthState = {
  authenticated: boolean;
  loading: boolean;
  csrfToken: string | null;
  sessionBinding: string | null;
  error: string | null;
  notice: string | null;
  login: (password: string) => Promise<void>;
  logout: () => Promise<void>;
};

const AuthContext = createContext<AuthState | null>(null);

function ambiguousAuthFailure(cause: unknown) {
  return !(cause instanceof ApiError) || cause.status >= 500 || cause.code === "invalid_response";
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const [authenticated, setAuthenticated] = useState(false);
  const [loading, setLoading] = useState(true);
  const [csrfToken, setCsrfToken] = useState<string | null>(null);
  const [sessionBinding, setSessionBinding] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const sessionChannel = useRef<BroadcastChannel | null>(null);
  const sessionEpoch = useRef(0);

  const installSession = useCallback((token: string, binding: string) => {
    setCsrfToken(token);
    setSessionBinding(binding);
    setAuthenticated(true);
    setError(null);
    setNotice(null);
  }, []);

  useEffect(() => {
    if (typeof BroadcastChannel === "undefined") return;
    const channel = new BroadcastChannel("synai-session");
    sessionChannel.current = channel;
    channel.onmessage = (event: MessageEvent<unknown>) => {
      if (event.data !== "changed") return;
      advanceSessionGeneration();
      sessionEpoch.current += 1;
      setAuthenticated(false);
      setCsrfToken(null);
      setSessionBinding(null);
      setLoading(false);
      setError(null);
      setNotice(null);
    };
    return () => {
      sessionChannel.current = null;
      channel.close();
    };
  }, []);

  useEffect(() => {
    let active = true;
    const onSessionExpired = () => {
      sessionEpoch.current += 1;
      setAuthenticated(false);
      setCsrfToken(null);
      setSessionBinding(null);
      setLoading(false);
    };
    window.addEventListener(SESSION_EXPIRED_EVENT, onSessionExpired);
    const initialize = async () => {
      const epoch = sessionEpoch.current;
      try {
        const session = await apiRequest<SessionResponse>("/api/v1/auth/session");
        if (!active || epoch !== sessionEpoch.current || !session.authenticated) return;
        if (!session.session_binding || !/^[a-f0-9]{64}$/.test(session.session_binding)) {
          throw new Error("Session binding is invalid.");
        }
        const csrf = await apiRequest<{ csrf_token: string; session_binding: string }>(
          "/api/v1/auth/csrf",
          { method: "POST" },
        );
        if (active && epoch === sessionEpoch.current) {
          if (csrf.session_binding !== session.session_binding) {
            notifySessionExpired();
            return;
          }
          installSession(csrf.csrf_token, csrf.session_binding);
        }
      } catch (cause) {
        if (active && epoch === sessionEpoch.current && !(cause instanceof Error && "status" in cause && cause.status === 401)) {
          setError("Authentication status is unavailable. Try again.");
        }
      } finally {
        if (active) setLoading(false);
      }
    };
    void initialize();
    return () => {
      active = false;
      window.removeEventListener(SESSION_EXPIRED_EVENT, onSessionExpired);
    };
  }, [installSession]);

  const login = useCallback(async (password: string) => {
    setError(null);
    const epoch = sessionEpoch.current;
    let responseBroadcast = false;
    const body: LoginRequest = { password };
    try {
      const result = await apiRequest<LoginResponse>("/api/v1/auth/login", {
        method: "POST",
        body: JSON.stringify(body),
      });
      sessionChannel.current?.postMessage("changed");
      responseBroadcast = true;
      if (epoch !== sessionEpoch.current || !/^[a-f0-9]{64}$/.test(result.session_binding)) {
        notifySessionExpired();
        throw new Error("Browser session changed while signing in. Try again.");
      }
      advanceSessionGeneration();
      sessionEpoch.current += 1;
      installSession(result.csrf_token, result.session_binding);
    } catch (cause) {
      if (!responseBroadcast && ambiguousAuthFailure(cause)) {
        sessionChannel.current?.postMessage("changed");
        notifySessionExpired();
      }
      setError(cause instanceof Error ? cause.message : "Sign in failed.");
      throw cause;
    }
  }, [installSession]);

  const logout = useCallback(async () => {
    if (!csrfToken) return;
    try {
      await apiRequest("/api/v1/auth/logout", { method: "POST" }, csrfToken);
    } catch (cause) {
      if (ambiguousAuthFailure(cause)) {
        sessionChannel.current?.postMessage("changed");
        notifySessionExpired();
        setNotice("Sign-out could not be confirmed by the server. Sign in again before continuing.");
      }
      throw cause;
    }
    sessionChannel.current?.postMessage("changed");
    advanceSessionGeneration();
    sessionEpoch.current += 1;
    setCsrfToken(null);
    setSessionBinding(null);
    setAuthenticated(false);
  }, [csrfToken]);

  const value = useMemo(
    () => ({ authenticated, loading, csrfToken, sessionBinding, error, notice, login, logout }),
    [authenticated, loading, csrfToken, sessionBinding, error, notice, login, logout],
  );
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthState {
  const value = useContext(AuthContext);
  if (!value) throw new Error("useAuth must be used within AuthProvider");
  return value;
}
