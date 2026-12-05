export interface TabItem<T extends string> {
  id: T;
  label: string;
}

export interface TabsProps<T extends string> {
  items: readonly TabItem<T>[];
  value: T;
  onChange: (value: T) => void;
}

export function Tabs<T extends string>({ items, value, onChange }: TabsProps<T>) {
  return (
    <div
      role="tablist"
      className="flex flex-wrap gap-1 border-b border-room-line pb-2"
    >
      {items.map((item) => {
        const active = item.id === value;
        return (
          <button
            key={item.id}
            type="button"
            role="tab"
            aria-selected={active}
            onClick={() => onChange(item.id)}
            className={`rounded px-2.5 py-1 text-xs transition-colors ${
              active
                ? 'bg-room text-ember'
                : 'text-ink-faint hover:text-ink-dim'
            }`}
          >
            {item.label}
          </button>
        );
      })}
    </div>
  );
}
