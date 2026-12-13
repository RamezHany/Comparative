/** Formatting and parsing helpers shared by the dashboard components. */

const numberFormat = new Intl.NumberFormat("en-US", {
  maximumFractionDigits: 1,
});

const integerFormat = new Intl.NumberFormat("en-US", {
  maximumFractionDigits: 0,
});

const digitFormatters = new Map<number, Intl.NumberFormat>();

function digitFormatter(digits: number): Intl.NumberFormat {
  let formatter = digitFormatters.get(digits);
  if (!formatter) {
    formatter = new Intl.NumberFormat("en-US", {
      minimumFractionDigits: digits,
      maximumFractionDigits: digits,
    });
    digitFormatters.set(digits, formatter);
  }
  return formatter;
}

export function num(value: number | null | undefined, digits = 1): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return "–";
  return digitFormatter(digits).format(value);
}

export function compact(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return "–";
  return numberFormat.format(value);
}

export function integer(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return "–";
  return integerFormat.format(value);
}

export function mbToGb(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return "–";
  return num(value / 1024, 1);
}

export function bytesToGb(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return "–";
  return num(value / 1024 ** 3, 1);
}

export function percent(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return "–";
  return `${num(value, value < 10 ? 1 : 0)}%`;
}

export function duration(ms: number | null | undefined): string {
  if (ms === null || ms === undefined || !Number.isFinite(ms)) return "–";
  if (ms < 1000) return `${integer(ms)} ms`;
  if (ms < 60_000) return `${num(ms / 1000, 2)} s`;
  return `${integer(ms / 60_000)} min ${integer((ms % 60_000) / 1000)} s`;
}

export function timestamp(value: string | null | undefined): string {
  if (!value) return "–";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString("en-US", {
    year: "numeric",
    month: "short",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

export function shortId(value: string): string {
  return value.length > 12 ? `${value.slice(0, 8)}…` : value;
}

export function parseJson<T>(value: string | T | null | undefined): T | null {
  if (value === null || value === undefined || value === "") return null;
  if (typeof value !== "string") return value;
  try {
    return JSON.parse(value) as T;
  } catch {
    return null;
  }
}

export function clampPercent(value: number | null | undefined): number {
  if (value === null || value === undefined || !Number.isFinite(value)) return 0;
  return Math.min(100, Math.max(0, value));
}

export type Tone = "good" | "warn" | "bad" | "neutral";

export function scoreTone(value: number | null | undefined): Tone {
  if (value === null || value === undefined || !Number.isFinite(value)) return "neutral";
  if (value >= 80) return "good";
  if (value >= 60) return "warn";
  return "bad";
}
