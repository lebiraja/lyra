export interface ToggleProps {
  checked: boolean;
  onChange: (checked: boolean) => void;
  label: string;
  disabled?: boolean;
}

export function Toggle({ checked, onChange, label, disabled = false }: ToggleProps) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      aria-label={label}
      disabled={disabled}
      onClick={() => onChange(!checked)}
      className={`inline-flex h-5 w-9 shrink-0 items-center rounded-full border transition-colors focus-visible:outline-1 focus-visible:outline-ember disabled:opacity-40 ${
        checked ? 'border-ember bg-ember/30' : 'border-room-line bg-room'
      }`}
    >
      <span
        className={`block h-3.5 w-3.5 rounded-full transition-transform ${
          checked ? 'translate-x-4 bg-ember' : 'translate-x-0.5 bg-ink-faint'
        }`}
      />
    </button>
  );
}
