import {
  createContext,
  useCallback,
  useContext,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";

import { LOGIN_PATH, navigate } from "./adminRouter";
import { AdminApiError } from "./api/adminApi";
import {
  changePassword,
  fetchIdentity,
  signIn,
  signOut,
  type StaffIdentity,
} from "./api/sessionApi";

interface AdminSessionValue {
  token: string | null;
  identity: StaffIdentity | null;
  /** Texto mostrado na tela de entrar depois de sair ou de a sessão terminar. */
  exitMessage: string | null;
  enter: (login: string, password: string) => Promise<void>;
  updatePassword: (current: string, next: string) => Promise<void>;
  /** Relê flags e telas no backend (mudanças valem na próxima requisição). */
  refresh: () => Promise<void>;
  leave: (message?: string | null) => void;
  /**
   * Trata o erro de uma chamada: 401 encerra a sessão com o texto do backend.
   * Devolve o texto para a tela mostrar nos outros casos.
   */
  handleError: (error: unknown) => string;
}

const AdminSessionContext = createContext<AdminSessionValue | null>(null);

/** Sessão da equipe só em memória: recarregar a página pede para entrar de novo. */
export function AdminSessionProvider({ children }: { children: ReactNode }) {
  const [token, setToken] = useState<string | null>(null);
  const [identity, setIdentity] = useState<StaffIdentity | null>(null);
  const [exitMessage, setExitMessage] = useState<string | null>(null);
  const tokenRef = useRef<string | null>(null);
  tokenRef.current = token;

  const leave = useCallback((message: string | null = null) => {
    if (tokenRef.current) {
      signOut(tokenRef.current);
    }
    // Sair de propósito não guarda a tela: quem entrar depois começa do painel.
    // (Na sessão expirada, a tela é guardada e volta depois de entrar.)
    navigate(LOGIN_PATH, { replace: true });
    tokenRef.current = null;
    setToken(null);
    setIdentity(null);
    setExitMessage(message);
  }, []);

  const expire = useCallback((message: string) => {
    // A sessão já terminou no servidor: não há logout a enviar.
    tokenRef.current = null;
    setToken(null);
    setIdentity(null);
    setExitMessage(message);
  }, []);

  const handleError = useCallback(
    (error: unknown): string => {
      if (error instanceof AdminApiError) {
        if (error.status === 401) {
          expire(error.message);
        }
        return error.message;
      }
      return "Algo deu errado. Tente de novo.";
    },
    [expire],
  );

  const enter = useCallback(async (login: string, password: string) => {
    const newToken = await signIn(login, password);
    const newIdentity = await fetchIdentity(newToken);
    tokenRef.current = newToken;
    setExitMessage(null);
    setToken(newToken);
    setIdentity(newIdentity);
  }, []);

  const updatePassword = useCallback(async (current: string, next: string) => {
    if (!tokenRef.current) {
      return;
    }
    setIdentity(await changePassword(tokenRef.current, current, next));
  }, []);

  const refresh = useCallback(async () => {
    if (!tokenRef.current) {
      return;
    }
    try {
      setIdentity(await fetchIdentity(tokenRef.current));
    } catch (error) {
      handleError(error);
    }
  }, [handleError]);

  const value = useMemo(
    () => ({
      token,
      identity,
      exitMessage,
      enter,
      updatePassword,
      refresh,
      leave,
      handleError,
    }),
    [
      token,
      identity,
      exitMessage,
      enter,
      updatePassword,
      refresh,
      leave,
      handleError,
    ],
  );

  return (
    <AdminSessionContext.Provider value={value}>
      {children}
    </AdminSessionContext.Provider>
  );
}

export function useAdminSession(): AdminSessionValue {
  const value = useContext(AdminSessionContext);
  if (!value) {
    throw new Error("useAdminSession precisa de AdminSessionProvider.");
  }
  return value;
}

/** Para as telas: token e identidade garantidos (só montadas com sessão). */
export function useStaff(): AdminSessionValue & {
  token: string;
  identity: StaffIdentity;
} {
  const value = useAdminSession();
  if (!value.token || !value.identity) {
    throw new Error("Tela da área /admin montada sem sessão.");
  }
  return value as AdminSessionValue & {
    token: string;
    identity: StaffIdentity;
  };
}
