/** Sessão da equipe: entrar, identidade (/me), troca de senha e sair. */

import { AdminApiError, request } from "./adminApi";

export type Screen = "documents" | "publication" | "access" | "audit";

export interface StaffIdentity {
  login: string;
  profile: string;
  profileName: string;
  status: string;
  mustChangePassword: boolean;
  flags: string[];
  screens: Screen[];
  notice: string | null;
}

interface IdentityPayload {
  login: string;
  profile: string;
  profile_name: string;
  status: string;
  must_change_password: boolean;
  flags: string[];
  screens: string[];
  notice: string | null;
}

const KNOWN_SCREENS: readonly Screen[] = [
  "documents",
  "publication",
  "access",
  "audit",
];

function toIdentity(payload: IdentityPayload): StaffIdentity {
  if (typeof payload?.login !== "string" || !Array.isArray(payload.flags)) {
    throw new AdminApiError(
      "A resposta do servidor está em um formato inesperado.",
      502,
    );
  }
  return {
    login: payload.login,
    profile: payload.profile,
    profileName: payload.profile_name,
    status: payload.status,
    mustChangePassword: payload.must_change_password,
    flags: payload.flags,
    // Telas que o front ainda não conhece são ignoradas; a regra é do backend.
    screens: payload.screens.filter((screen): screen is Screen =>
      KNOWN_SCREENS.includes(screen as Screen),
    ),
    notice: payload.notice,
  };
}

export async function signIn(login: string, password: string): Promise<string> {
  const payload = await request<{ token: string }>("/api/access/login", {
    json: { login, password },
  });
  if (typeof payload?.token !== "string") {
    throw new AdminApiError(
      "A resposta do servidor está em um formato inesperado.",
      502,
    );
  }
  return payload.token;
}

export async function fetchIdentity(token: string): Promise<StaffIdentity> {
  return toIdentity(
    await request<IdentityPayload>("/api/access/me", { token }),
  );
}

export async function changePassword(
  token: string,
  currentPassword: string,
  newPassword: string,
): Promise<StaffIdentity> {
  return toIdentity(
    await request<IdentityPayload>("/api/access/password", {
      token,
      json: { current_password: currentPassword, new_password: newPassword },
    }),
  );
}

/** Não espera a rede: a interface sai na hora. */
export function signOut(token: string): void {
  void request("/api/access/logout", { token, method: "POST" }).catch(
    () => undefined,
  );
}
