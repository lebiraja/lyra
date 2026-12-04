import type { ReactNode } from 'react';
import { X } from 'lucide-react';

export interface DrawerProps {
  open: boolean;
  onClose: () => void;
  side?: 'left' | 'right';
  title: string;
  children: ReactNode;
}

export function Drawer({ open, onClose, side = 'right', title, children }: DrawerProps) {
  const isLeft = side === 'left';
  // Desktop: side drawer; Mobile: bottom sheet on right drawer, left slide on left drawer
  const positionClasses = isLeft
    ? `inset-y-0 left-0 w-72 border-r ${open ? 'translate-x-0' : '-translate-x-full'}`
    : `inset-x-0 bottom-0 max-h-[85vh] rounded-t-lg border-t sm:inset-x-auto sm:inset-y-0 sm:right-0 sm:max-h-none sm:w-96 sm:rounded-none sm:border-t-0 sm:border-l ${
        open ? 'translate-y-0 sm:translate-x-0' : 'translate-y-full sm:translate-y-0 sm:translate-x-full'
      }`;

  return (
    <>
      {open && (
        <button
          type="button"
          aria-label={`Close ${title}`}
          className="fixed inset-0 z-30 bg-black/55"
          onClick={onClose}
        />
      )}
      <aside
        role="dialog"
        aria-label={title}
        aria-hidden={!open}
        className={`fixed z-40 flex flex-col border-room-line bg-room-soft transition-transform duration-200 ${positionClasses}`}
      >
        <div className="flex items-center justify-between border-b border-room-line px-4 py-3">
          <h2 className="text-sm font-normal text-ink-dim">{title}</h2>
          <button
            type="button"
            onClick={onClose}
            aria-label={`Close ${title}`}
            className="rounded p-1 text-ink-faint hover:text-ink"
          >
            <X className="h-4 w-4" />
          </button>
        </div>
        <div className="flex-1 overflow-y-auto p-4">{children}</div>
      </aside>
    </>
  );
}
