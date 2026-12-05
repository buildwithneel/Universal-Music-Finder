import type { HTMLAttributes } from 'react';
import { cn } from '@/utils/format';

export type BadgeVariant = 'neutral' | 'brand' | 'signal' | 'warning' | 'danger' | 'success';

interface BadgeProps extends HTMLAttributes<HTMLSpanElement> {
  variant?: BadgeVariant;
}

const BADGE_CLASSES: Record<BadgeVariant, string> = {
  neutral: 'border-slate-200 bg-slate-100 text-slate-700',
  brand: 'border-brand-100 bg-brand-50 text-brand-700',
  signal: 'border-teal-200 bg-signal-50 text-signal-700',
  success: 'border-emerald-200 bg-emerald-50 text-emerald-700',
  warning: 'border-amber-200 bg-amber-50 text-amber-800',
  danger: 'border-red-200 bg-red-50 text-red-700',
};

export function Badge({ variant = 'neutral', className, ...props }: BadgeProps) {
  return (
    <span
      className={cn(
        'inline-flex items-center gap-1 rounded-full border px-2.5 py-0.5 text-xs font-medium',
        BADGE_CLASSES[variant],
        className,
      )}
      {...props}
    />
  );
}
