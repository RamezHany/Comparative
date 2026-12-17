/** Shared labels for the fixed benchmark contract. */

export const CATEGORY_KEYS = [
  "seo_mcp",
  "analytics_mcp",
  "content_seo",
  "coding_bugfix",
  "coding_ui",
  "planning",
  "ideation",
  "multi_tool",
  "scene_3d_web",
  "blender_mcp",
  "system1_noul",
  "system1_choice",
  "system1_score",
] as const;

const CATEGORY_LABELS: Record<string, string> = {
  seo_mcp: "SEO & meta tags",
  analytics_mcp: "GA diagnostics",
  content_seo: "SEO content",
  coding_bugfix: "Bug fixes",
  coding_ui: "UI implementation",
  planning: "Technical planning",
  ideation: "Ideation",
  multi_tool: "Multi-tool calling",
  scene_3d_web: "3D Web (Three.js + GSAP)",
  blender_mcp: "Blender MCP 3D",
  system1_noul: "System 1 · Noul (True/False)",
  system1_choice: "System 1 · Choice Routing",
  system1_score: "System 1 · Score Grading",
  system1_decisions: "System 1 Decisions",
  seo_analytics_mcp: "SEO & GA MCP",
  ui_planning: "UI & planning",
  uncategorized: "General",
};

export function categoryLabel(key: string): string {
  return CATEGORY_LABELS[key] ?? key;
}

export interface WinnerCardDefinition {
  key: string;
  title: string;
  caption: string;
  unit: "score" | "speed" | "memory";
}

export const WINNER_CARDS: WinnerCardDefinition[] = [
  { key: "best_overall", title: "Best Overall", caption: "Highest average score", unit: "score" },
  { key: "best_seo_analytics_mcp", title: "Best for SEO & GA MCP", caption: "Audits, analytics, content", unit: "score" },
  { key: "best_coding_bugfix", title: "Best for Coding & Bug Fixes", caption: "Real Python defect repair", unit: "score" },
  { key: "best_ui_planning", title: "Best for UI & Planning", caption: "Accessible UI and architecture", unit: "score" },
  { key: "best_ideation", title: "Best for Ideation", caption: "Distinct growth experiments", unit: "score" },
  { key: "best_multi_tool", title: "Best for Multi-Tool Calling", caption: "Chained enterprise tool use", unit: "score" },
  { key: "best_3d_blender", title: "Best for 3D & Blender MCP", caption: "Three.js, GSAP, Blender MCP", unit: "score" },
  { key: "best_system1_decisions", title: "Best for System 1 Decisions", caption: "Noul, choice routing, severity grading", unit: "score" },
  { key: "fastest_model", title: "Fastest Throughput", caption: "Highest average tokens/s", unit: "speed" },
  { key: "lightest_footprint", title: "Lightest Memory Footprint", caption: "Lowest peak VRAM/RAM", unit: "memory" },
];

export const LIFECYCLE_PHASES = [
  "Unloading previous",
  "Loading model",
  "Running tasks",
  "Releasing memory",
] as const;

export const TERMINAL_EVENTS: ReadonlySet<string> = new Set([
  "run_completed",
  "run_failed",
  "run_cancelled",
]);
