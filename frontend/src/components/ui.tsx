import type { ButtonHTMLAttributes, ReactNode } from "react";
import type { Tone } from "../lib/format";

export const focusRing =
  "focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent";

const pillTones: Record<Tone, string> = {
  good: "border-positive/40 bg-positive/10 text-positive",
  warn: "border-warning/40 bg-warning/10 text-warning",
  bad: "border-negative/40 bg-negative/10 text-negative",
  neutral: "border-line bg-elevated text-muted",
};

const barTones: Record<Tone, string> = {
  good: "bg-positive",
  warn: "bg-warning",
  bad: "bg-negative",
  neutral: "bg-accent",
};

export function Card({
  children,
  className = "",
}: {
  children: ReactNode;
  className?: string;
}) {
  return (
    <section className={`rounded-lg border border-line bg-surface ${className}`}>
      {children}
    </section>
  );
}

export function CardHeader({
  title,
  subtitle,
  action,
}: {
  title: ReactNode;
  subtitle?: ReactNode;
  action?: ReactNode;
}) {
  return (
    <header className="flex flex-wrap items-start justify-between gap-3 border-b border-line px-4 py-3">
      <div className="min-w-0">
        <h2 className="text-sm font-semibold tracking-wide text-ink uppercase">
          {title}
        </h2>
        {subtitle ? (
          <p className="mt-1 text-xs leading-relaxed text-muted">{subtitle}</p>
        ) : null}
      </div>
      {action ? <div className="max-w-full min-w-0 sm:shrink-0">{action}</div> : null}
    </header>
  );
}

export function Pill({
  children,
  tone = "neutral",
  className = "",
  title,
}: {
  children: ReactNode;
  tone?: Tone;
  className?: string;
  title?: string;
}) {
  return (
    <span
      title={title}
      className={`inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 text-[11px] font-medium whitespace-nowrap ${pillTones[tone]} ${className}`}
    >
      {children}
    </span>
  );
}

export function StatusDot({ tone = "neutral" }: { tone?: Tone }) {
  const dot: Record<Tone, string> = {
    good: "bg-positive shadow-[0_0_8px_rgba(52,211,153,0.7)]",
    warn: "bg-warning shadow-[0_0_8px_rgba(251,191,36,0.6)]",
    bad: "bg-negative shadow-[0_0_8px_rgba(248,113,113,0.6)]",
    neutral: "bg-muted",
  };
  return (
    <span
      aria-hidden="true"
      className={`inline-block size-2 shrink-0 rounded-full ${dot[tone]}`}
    />
  );
}

export function Meter({
  value,
  label,
  tone = "accent",
  className = "",
}: {
  value: number;
  label: string;
  tone?: Tone | "accent";
  className?: string;
}) {
  const clamped = Math.min(100, Math.max(0, value));
  const color = tone === "accent" ? "bg-accent" : barTones[tone];
  return (
    <div
      role="meter"
      aria-label={label}
      aria-valuenow={Math.round(clamped)}
      aria-valuemin={0}
      aria-valuemax={100}
      className={`h-1.5 w-full overflow-hidden rounded-full bg-elevated ${className}`}
    >
      <div
        className={`h-full rounded-full transition-[width] duration-300 ${color}`}
        style={{ width: `${clamped}%` }}
      />
    </div>
  );
}

export function Metric({
  label,
  value,
  unit,
  tone,
}: {
  label: string;
  value: ReactNode;
  unit?: string;
  tone?: Tone;
}) {
  const valueTone: Record<Tone, string> = {
    good: "text-positive",
    warn: "text-warning",
    bad: "text-negative",
    neutral: "text-ink",
  };
  return (
    <div className="min-w-0">
      <div className="text-[10px] font-semibold tracking-wider text-muted uppercase">
        {label}
      </div>
      <div
        className={`mt-0.5 font-mono text-sm font-semibold tabular-nums ${tone ? valueTone[tone] : "text-ink"}`}
      >
        {value}
        {unit ? <span className="ml-1 text-xs font-normal text-muted">{unit}</span> : null}
      </div>
    </div>
  );
}

type ButtonProps = ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: "primary" | "secondary" | "ghost" | "danger";
  size?: "sm" | "md";
  busy?: boolean;
};

const buttonVariants: Record<NonNullable<ButtonProps["variant"]>, string> = {
  primary:
    "border border-accent bg-accent text-canvas font-semibold hover:border-sky-300 hover:bg-sky-300",
  secondary:
    "border border-line bg-elevated text-ink hover:border-accent/60 hover:bg-[#1b2942]",
  ghost: "border border-transparent text-muted hover:bg-elevated hover:text-ink",
  danger:
    "border border-negative/40 bg-negative/10 text-negative hover:border-negative/70 hover:bg-negative/20",
};

export function Button({
  variant = "secondary",
  size = "md",
  busy = false,
  className = "",
  disabled,
  children,
  ...rest
}: ButtonProps) {
  return (
    <button
      type="button"
      disabled={disabled || busy}
      className={`inline-flex items-center justify-center gap-2 rounded-md transition-colors disabled:cursor-not-allowed disabled:opacity-50 ${size === "sm" ? "px-2.5 py-1 text-xs" : "px-3.5 py-2 text-sm"} ${buttonVariants[variant]} ${focusRing} ${className}`}
      {...rest}
    >
      {busy ? <Spinner /> : null}
      {children}
    </button>
  );
}

export function Spinner() {
  return (
    <span
      aria-hidden="true"
      className="size-3 animate-spin rounded-full border-2 border-current border-t-transparent"
    />
  );
}

export function EmptyState({
  title,
  message,
  action,
}: {
  title: string;
  message: string;
  action?: ReactNode;
}) {
  return (
    <div className="flex flex-col items-center justify-center gap-3 px-6 py-12 text-center">
      <div className="rounded-md border border-dashed border-line px-4 py-3 font-mono text-xs text-muted">
        NO DATA
      </div>
      <div>
        <p className="text-sm font-semibold text-ink">{title}</p>
        <p className="mx-auto mt-1 max-w-md text-xs leading-relaxed text-muted">
          {message}
        </p>
      </div>
      {action}
    </div>
  );
}

export function ErrorNote({ message }: { message: string }) {
  return (
    <div
      role="alert"
      className="rounded-md border border-negative/40 bg-negative/10 px-3 py-2 text-xs leading-relaxed text-negative"
    >
      {message}
    </div>
  );
}

export function InlineNote({ children }: { children: ReactNode }) {
  return (
    <p className="text-xs leading-relaxed text-muted" role="note">
      {children}
    </p>
  );
}
