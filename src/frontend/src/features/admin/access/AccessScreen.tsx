import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";

import { useStaff } from "../AdminSession";
import {
  createUser,
  listProfiles,
  listUsers,
  resetPassword,
  updateUser,
  type Flag,
  type Profile,
  type StaffUser,
  type TemporaryPassword,
  type UserChanges,
} from "../api/accessApi";
import { ErrorMessage, Notice, PageTitle } from "../components";
import { formatDate } from "../documents/labels";
import { FlagChoices } from "./FlagChoices";
import { ProfilesSection } from "./ProfilesSection";
import { STATUS_LABELS, flagLabel } from "./labels";
import { TemporaryPasswordPanel } from "./TemporaryPasswordPanel";

/** /admin/acessos: pessoas da equipe (e a relatora) e perfis. Flag manage_access. */
export function AccessScreen() {
  const { token, identity, handleError, refresh } = useStaff();
  const [users, setUsers] = useState<StaffUser[] | null>(null);
  const [profiles, setProfiles] = useState<Profile[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [secret, setSecret] = useState<TemporaryPassword | null>(null);
  const [creating, setCreating] = useState(false);
  const [editing, setEditing] = useState<string | null>(null);

  const load = useCallback(() => {
    Promise.all([listUsers(token), listProfiles(token)])
      .then(([userList, profileList]) => {
        setUsers(userList);
        setProfiles(profileList);
      })
      .catch((caught) => setError(handleError(caught)));
  }, [token, handleError]);

  useEffect(load, [load]);

  const profileName = (id: string) =>
    profiles.find((item) => item.id === id)?.name ?? id;

  /** Mensagem de sucesso; se a mudança foi em quem está usando a tela, relê o próprio acesso. */
  const changed = (user: StaffUser, message: string) => {
    setError(null);
    setNotice(message);
    load();
    if (user.login === identity.login) {
      void refresh();
    }
  };

  return (
    <main className="admin__main">
      <PageTitle>Acessos</PageTitle>
      {notice && <Notice>{notice}</Notice>}
      <ErrorMessage message={error} />
      {secret && (
        <TemporaryPasswordPanel
          result={secret}
          onClose={() => {
            setSecret(null);
            setNotice("Senha provisória fechada. Ela não aparece de novo.");
          }}
        />
      )}

      <section className="admin-section" aria-labelledby="users-title">
        <h2 className="admin-panel__title" id="users-title">
          Pessoas {users && `(${users.length})`}
        </h2>
        {!creating && (
          <button
            className="admin-button"
            type="button"
            onClick={() => {
              setNotice(null);
              setCreating(true);
            }}
          >
            Nova pessoa
          </button>
        )}
        {creating && (
          <NewUserForm
            profiles={profiles}
            onCancel={() => setCreating(false)}
            onCreated={(result) => {
              setCreating(false);
              setSecret(result);
              setNotice(null);
              load();
            }}
          />
        )}
        {users === null && !error && <p className="admin__hint">Carregando…</p>}
        {users && (
          <div className="admin-table__wrap">
            <table className="admin-table">
              <caption className="visually-hidden">Pessoas com acesso</caption>
              <thead>
                <tr>
                  <th scope="col">Pessoa</th>
                  <th scope="col">Perfil e permissões</th>
                  <th scope="col">Situação</th>
                  <th scope="col">Ações</th>
                </tr>
              </thead>
              <tbody>
                {users.map((user) => (
                  <tr key={user.id}>
                    <td data-label="Pessoa">
                      <div>
                        <span className="admin-break">{user.login}</span>
                        <span className="admin-table__sub">
                          {user.kind === "reporter" ? "relatora · " : ""}desde{" "}
                          {formatDate(user.created_at)}
                          {user.login === identity.login && " · você"}
                        </span>
                      </div>
                    </td>
                    <td data-label="Perfil">
                      <div>
                        {profileName(user.profile)}
                        <span className="admin-table__sub">
                          {user.flags.length > 0
                            ? user.flags.map(flagLabel).join(" · ")
                            : "nenhuma permissão"}
                        </span>
                      </div>
                    </td>
                    <td data-label="Situação">
                      <span
                        className={`admin-badge admin-badge--user-${user.status}`}
                      >
                        {STATUS_LABELS[user.status]}
                      </span>
                    </td>
                    <td data-label="Ações">
                      <button
                        className="admin-button admin-button--quiet"
                        type="button"
                        aria-expanded={editing === user.id}
                        aria-controls="user-editor"
                        onClick={() => {
                          setNotice(null);
                          setEditing(editing === user.id ? null : user.id);
                        }}
                      >
                        {editing === user.id ? "Fechar" : "Gerenciar"}
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {users &&
          editing &&
          (() => {
            const user = users.find((item) => item.id === editing);
            return user ? (
              <UserEditor
                key={`${user.id}:${user.profile}:${user.flags.join()}:${user.status}`}
                user={user}
                profiles={profiles}
                self={user.login === identity.login}
                onChanged={(updated, message) => changed(updated, message)}
                onSecret={(result) => {
                  setSecret(result);
                  setNotice(null);
                  load();
                }}
                onClose={() => setEditing(null)}
              />
            ) : null;
          })()}
      </section>

      <ProfilesSection
        profiles={profiles}
        onChanged={(message) => {
          setNotice(message);
          load();
          void refresh();
        }}
      />
    </main>
  );
}

function NewUserForm({
  profiles,
  onCancel,
  onCreated,
}: {
  profiles: Profile[];
  onCancel: () => void;
  onCreated: (result: TemporaryPassword) => void;
}) {
  const { token, handleError } = useStaff();
  const [login, setLogin] = useState("");
  const [profile, setProfile] = useState(profiles[0]?.id ?? "");
  const [error, setError] = useState<string | null>(null);
  const [sending, setSending] = useState(false);

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setSending(true);
    setError(null);
    try {
      onCreated(await createUser(token, login, profile));
    } catch (caught) {
      setError(handleError(caught));
    } finally {
      setSending(false);
    }
  };

  return (
    <form className="admin-form admin-panel" onSubmit={submit} noValidate>
      <h3 className="admin-panel__title">Nova pessoa</h3>
      <label className="admin-form__field">
        <span>E-mail (é o login)</span>
        <input
          type="email"
          autoComplete="off"
          value={login}
          onChange={(event) => setLogin(event.target.value)}
          required
          autoFocus
        />
      </label>
      <ProfileSelect
        profiles={profiles}
        value={profile}
        onChange={setProfile}
      />
      <p className="admin-form__hint">
        Uma senha provisória é gerada e mostrada uma única vez. A pessoa troca
        no primeiro acesso.
      </p>
      <ErrorMessage message={error} />
      <div className="admin-actions">
        <button className="admin-button" type="submit" disabled={sending}>
          {sending ? "Criando…" : "Criar acesso"}
        </button>
        <button
          className="admin-button admin-button--quiet"
          type="button"
          onClick={onCancel}
        >
          Cancelar
        </button>
      </div>
    </form>
  );
}

function ProfileSelect({
  profiles,
  value,
  onChange,
}: {
  profiles: Profile[];
  value: string;
  onChange: (id: string) => void;
}) {
  return (
    <label className="admin-form__field">
      <span>Perfil</span>
      <select value={value} onChange={(event) => onChange(event.target.value)}>
        {profiles.map((profile) => (
          <option key={profile.id} value={profile.id}>
            {profile.name}
          </option>
        ))}
      </select>
    </label>
  );
}

function sameFlags(a: Flag[], b: Flag[]) {
  return a.length === b.length && a.every((flag) => b.includes(flag));
}

function UserEditor({
  user,
  profiles,
  self,
  onChanged,
  onSecret,
  onClose,
}: {
  user: StaffUser;
  profiles: Profile[];
  self: boolean;
  onChanged: (user: StaffUser, message: string) => void;
  onSecret: (result: TemporaryPassword) => void;
  onClose: () => void;
}) {
  const { token, handleError } = useStaff();
  const panel = useRef<HTMLElement | null>(null);
  // Abre logo abaixo da tabela: leva foco e rolagem até ele (no celular fica fora da tela).
  useEffect(() => {
    panel.current?.focus();
    panel.current?.scrollIntoView({ block: "nearest" });
  }, []);
  const [profile, setProfile] = useState(user.profile);
  const [flags, setFlags] = useState<Flag[]>(user.flags);
  const [confirm, setConfirm] = useState<"disable" | "reset" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const run = async (action: () => Promise<void>) => {
    setBusy(true);
    setError(null);
    try {
      await action();
    } catch (caught) {
      setError(handleError(caught));
    } finally {
      setBusy(false);
      setConfirm(null);
    }
  };

  const chooseProfile = (id: string) => {
    setProfile(id);
    setFlags(profiles.find((item) => item.id === id)?.flags ?? flags);
  };

  const save = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const changes: UserChanges = {};
    if (profile !== user.profile) {
      changes.profile = profile;
    }
    const base = changes.profile
      ? (profiles.find((item) => item.id === profile)?.flags ?? [])
      : user.flags;
    if (!sameFlags(flags, base)) {
      changes.flags = flags;
    }
    if (!changes.profile && !changes.flags) {
      setError("Nada foi alterado.");
      return;
    }
    void run(async () => {
      const updated = await updateUser(token, user.id, changes);
      onChanged(updated, `Acesso de ${updated.login} atualizado.`);
    });
  };

  const setStatus = (status: "active" | "disabled") =>
    run(async () => {
      const updated = await updateUser(token, user.id, { status });
      onChanged(
        updated,
        status === "disabled"
          ? `${updated.login} desativado. As sessões abertas dessa pessoa deixam de valer.`
          : `${updated.login} reativado (${STATUS_LABELS[updated.status].toLowerCase()}).`,
      );
    });

  return (
    <section
      className="admin-panel"
      id="user-editor"
      aria-labelledby="user-editor-title"
      tabIndex={-1}
      ref={panel}
    >
      <h3 className="admin-panel__title" id="user-editor-title">
        Gerenciar {user.login}
        {self && " (você)"}
      </h3>
      <form className="admin-form" onSubmit={save} noValidate>
        <ProfileSelect
          profiles={profiles}
          value={profile}
          onChange={chooseProfile}
        />
        <FlagChoices
          legend="Permissões (escolher um perfil copia as dele; ajuste uma a uma se precisar)"
          value={flags}
          onChange={setFlags}
        />
        <button className="admin-button" type="submit" disabled={busy}>
          Salvar perfil e permissões
        </button>
      </form>

      <div className="admin-actions">
        {user.status === "disabled" ? (
          <button
            className="admin-button admin-button--quiet"
            type="button"
            disabled={busy}
            onClick={() => setStatus("active")}
          >
            Reativar
          </button>
        ) : (
          confirm !== "disable" && (
            <button
              className="admin-button admin-button--quiet"
              type="button"
              disabled={busy}
              onClick={() => setConfirm("disable")}
            >
              Desativar
            </button>
          )
        )}
        {user.status !== "disabled" && confirm !== "reset" && (
          <button
            className="admin-button admin-button--quiet"
            type="button"
            disabled={busy}
            onClick={() => setConfirm("reset")}
          >
            Gerar senha provisória
          </button>
        )}
        <button
          className="admin-button admin-button--quiet"
          type="button"
          onClick={onClose}
        >
          Fechar
        </button>
      </div>

      {confirm && (
        <div className="admin-confirm" role="group" aria-label="Confirmação">
          <p>
            {confirm === "disable"
              ? `${user.login} deixa de entrar e as sessões abertas deixam de valer. Dá para reativar depois.`
              : `A senha atual de ${user.login} deixa de valer, e as sessões abertas ficam bloqueadas até a pessoa trocar a senha provisória. A nova senha aparece uma única vez.`}
          </p>
          <div className="admin-actions">
            <button
              className="admin-button"
              type="button"
              disabled={busy}
              onClick={() =>
                confirm === "disable"
                  ? setStatus("disabled")
                  : run(async () =>
                      onSecret(await resetPassword(token, user.id)),
                    )
              }
            >
              {confirm === "disable" ? "Confirmar desativação" : "Gerar senha"}
            </button>
            <button
              className="admin-button admin-button--quiet"
              type="button"
              onClick={() => setConfirm(null)}
              autoFocus
            >
              Cancelar
            </button>
          </div>
        </div>
      )}
      <ErrorMessage message={error} />
    </section>
  );
}
