import { useState, type FormEvent } from "react";

import { useStaff } from "../AdminSession";
import {
  createProfile,
  updateProfile,
  type Flag,
  type Profile,
} from "../api/accessApi";
import { ErrorMessage } from "../components";
import { FlagChoices } from "./FlagChoices";
import { flagLabel } from "./labels";

/** Perfis: os padrão só aparecem; os personalizados podem ser criados e editados. */
export function ProfilesSection({
  profiles,
  onChanged,
}: {
  profiles: Profile[];
  onChanged: (message: string) => void;
}) {
  const [editing, setEditing] = useState<Profile | "new" | null>(null);

  return (
    <section className="admin-section" aria-labelledby="profiles-title">
      <h2 className="admin-panel__title" id="profiles-title">
        Perfis ({profiles.length})
      </h2>
      <p className="admin__hint">
        O perfil é um ponto de partida: ao escolher um perfil para a pessoa, ela
        recebe as permissões dele. Mudar um perfil depois não muda quem já o
        usa.
      </p>
      {editing !== "new" && (
        <button
          className="admin-button admin-button--quiet"
          type="button"
          onClick={() => setEditing("new")}
        >
          Novo perfil
        </button>
      )}
      {editing && (
        <ProfileForm
          key={editing === "new" ? "new" : editing.id}
          profile={editing === "new" ? null : editing}
          onCancel={() => setEditing(null)}
          onSaved={(message) => {
            setEditing(null);
            onChanged(message);
          }}
        />
      )}
      <ul className="admin-profiles">
        {profiles.map((profile) => (
          <li key={profile.id} className="admin-chunk">
            <p className="admin-chunk__head">
              <strong>{profile.name}</strong>
              <span className="admin__hint">
                {" "}
                · {profile.id}
                {profile.builtin && " · padrão, não muda"}
              </span>
            </p>
            <p className="admin-table__sub">
              {profile.flags.length > 0
                ? profile.flags.map(flagLabel).join(" · ")
                : "nenhuma permissão"}
            </p>
            {!profile.builtin && (
              <button
                className="admin-button admin-button--quiet"
                type="button"
                onClick={() => setEditing(profile)}
              >
                Editar {profile.name}
              </button>
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}

function ProfileForm({
  profile,
  onCancel,
  onSaved,
}: {
  profile: Profile | null;
  onCancel: () => void;
  onSaved: (message: string) => void;
}) {
  const { token, handleError } = useStaff();
  const [id, setId] = useState("");
  const [name, setName] = useState(profile?.name ?? "");
  const [flags, setFlags] = useState<Flag[]>(profile?.flags ?? []);
  const [error, setError] = useState<string | null>(null);
  const [sending, setSending] = useState(false);

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setSending(true);
    setError(null);
    try {
      const saved = profile
        ? await updateProfile(token, profile.id, name, flags)
        : await createProfile(token, id, name, flags);
      onSaved(
        profile
          ? `Perfil ${saved.name} atualizado.`
          : `Perfil ${saved.name} criado.`,
      );
    } catch (caught) {
      setError(handleError(caught));
    } finally {
      setSending(false);
    }
  };

  return (
    <form className="admin-form admin-panel" onSubmit={submit} noValidate>
      <h3 className="admin-panel__title">
        {profile ? `Editar ${profile.name}` : "Novo perfil"}
      </h3>
      {!profile && (
        <label className="admin-form__field">
          <span>Identificador</span>
          <input
            value={id}
            onChange={(event) => setId(event.target.value)}
            aria-describedby="profile-id-hint"
            autoFocus
          />
          <span className="admin-form__hint" id="profile-id-hint">
            Letras minúsculas, números, hífen ou sublinhado, começando por letra. Não muda depois.
          </span>
        </label>
      )}
      <label className="admin-form__field">
        <span>Nome</span>
        <input value={name} onChange={(event) => setName(event.target.value)} />
      </label>
      <FlagChoices
        legend="Permissões do perfil"
        value={flags}
        onChange={setFlags}
      />
      <ErrorMessage message={error} />
      <div className="admin-actions">
        <button className="admin-button" type="submit" disabled={sending}>
          {profile ? "Salvar perfil" : "Criar perfil"}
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
