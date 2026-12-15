import { request } from "./adminApi";

const BASE = "/api/access";

export type Flag =
  | "manage_access"
  | "manage_documents"
  | "review_documents"
  | "publish_documents"
  | "view_audit_log"
  | "report";

export type UserStatus = "pending" | "active" | "disabled";

export interface StaffUser {
  id: string;
  login: string;
  kind: "staff" | "reporter";
  profile: string;
  status: UserStatus;
  flags: Flag[];
  must_change_password: boolean;
  created_at: string;
  activated_at: string | null;
}

export interface TemporaryPassword {
  user: StaffUser;
  temporary_password: string;
  notice: string;
}

export interface Profile {
  id: string;
  name: string;
  flags: Flag[];
  builtin: boolean;
}

export interface UserChanges {
  profile?: string;
  flags?: Flag[];
  status?: "active" | "disabled";
}

export const listUsers = (token: string) =>
  request<StaffUser[]>(`${BASE}/users`, { token });

export const createUser = (token: string, login: string, profile: string) =>
  request<TemporaryPassword>(`${BASE}/users`, {
    token,
    json: { login: login.trim(), profile },
  });

export const updateUser = (token: string, id: string, changes: UserChanges) =>
  request<StaffUser>(`${BASE}/users/${encodeURIComponent(id)}`, {
    token,
    method: "PATCH",
    json: changes,
  });

export const resetPassword = (token: string, id: string) =>
  request<TemporaryPassword>(
    `${BASE}/users/${encodeURIComponent(id)}/reset-password`,
    {
      token,
      method: "POST",
    },
  );

export const listProfiles = (token: string) =>
  request<Profile[]>(`${BASE}/profiles`, { token });

export const createProfile = (
  token: string,
  id: string,
  name: string,
  flags: Flag[],
) =>
  request<Profile>(`${BASE}/profiles`, {
    token,
    json: { id: id.trim(), name: name.trim(), flags },
  });

export const updateProfile = (
  token: string,
  id: string,
  name: string,
  flags: Flag[],
) =>
  request<Profile>(`${BASE}/profiles/${encodeURIComponent(id)}`, {
    token,
    method: "PATCH",
    json: { name: name.trim(), flags },
  });
