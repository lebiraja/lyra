import type { ButtonHTMLAttributes } from 'react';

type ButtonVariant = 'default' | 'ghost' | 'outline' | 'ember';
type ButtonSize = 'sm' | 'md';

export interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: ButtonVariant;
  size?: ButtonSize;
}

const VARIANT_CLASSES: Record<ButtonVariant, string> = {
  default: 'border border-room-line bg-room-soft text-ink hover:border-ember-soft hover:text-ember',
  ghost: 'text-ink-dim hover:text-ink hover:bg-room-soft/60',
  outline: 'border border-room-line text-ink-dim hover:border-ink-dim hover:text-ink',
  ember: 'border border-ember/50 bg-ember/10 text-ember hover:bg-ember/20',
};

const SIZE_CLASSES: Record<ButtonSize, string> = {
  sm: 'px-2.5 py-1 text-xs',
  md: 'px-4 py-2 text-sm',
};

export function Button({
  variant = 'default',
  size = 'md',
  className = '',
  type = 'button',
  ...props
}: ButtonProps) {
  return (
    <button
      type={type}
      className={`inline-flex items-center justify-center gap-1.5 rounded transition-colors focus-visible:outline-1 focus-visible:outline-ember disabled:pointer-events-none disabled:opacity-40 ${VARIANT_CLASSES[variant]} ${SIZE_CLASSES[size]} ${className}`}
      {...props}
    />
  );
}
