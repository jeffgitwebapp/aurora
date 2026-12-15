import type { Flag } from "../api/accessApi";
import { FLAGS } from "./labels";

/** Caixas de permissão; quem valida a combinação é o backend. */
export function FlagChoices({
  legend,
  value,
  onChange,
  disabled = false,
}: {
  legend: string;
  value: Flag[];
  onChange: (flags: Flag[]) => void;
  disabled?: boolean;
}) {
  const toggle = (flag: Flag, on: boolean) =>
    onChange(on ? [...value, flag] : value.filter((item) => item !== flag));
  return (
    <fieldset className="admin-form__choices">
      <legend className="admin-form__legend">{legend}</legend>
      {FLAGS.map((flag) => (
        <label key={flag.id} className="admin-form__check">
          <input
            type="checkbox"
            checked={value.includes(flag.id)}
            disabled={disabled}
            onChange={(event) => toggle(flag.id, event.target.checked)}
          />
          <span>{flag.label}</span>
        </label>
      ))}
    </fieldset>
  );
}
