# Benchmarks

This document explains the six fixed suites, the fourteen tasks they contain, and the deterministic scoring used to compare models. Every model receives the same prompts, fixtures, tool definitions, and turn limits, so scores stay comparable from run to run.

## Design principles

- **Identical inputs**: prompts and fixtures are fixed in `backend/app/benchmarks/suites.py`. Task prompts ask for English answers.
- **Deterministic environments**: tool tasks run against in-memory MCP sandboxes. No live website, analytics account, or external API is contacted.
- **Grounded answers**: numeric claims are checked against the values the tools actually returned. Fabricated figures reduce the score.
- **Bounded scores**: every evaluation returns a score from 0 to 100, rounded to two decimals. A score of 60 or above is a pass.
- **Real execution**: the coding bugfix is scored by running the submitted Python in an isolated subprocess, not by string matching alone.

Six suites, fourteen tasks:

| Suite ID | Suite title | Tasks |
| --- | --- | --- |
| `seo_analytics_mcp` | Website Management, SEO & Google Analytics MCP | 3 |
| `coding_engineering` | Coding, UI & Technical Planning | 3 |
| `ideation` | Ideation & Product Strategy | 1 |
| `multi_tool_orchestration` | Multi-Tool Calling & Orchestration | 1 |
| `system1_decisions` | System 1 Decision Models (Noul, Choice & Score) | 3 |
| `scene_3d_blender` | 3D Graphics (Three.js + GSAP) & Blender MCP | 3 |

A run uses `full` mode for all discovered LLM models or `custom` mode for selected `model_ids` and `suite_ids`. A custom run can also supply `task_ids` to select individual tasks; when present, `task_ids` take precedence over `suite_ids`. The dashboard selects every task by default and lets you toggle whole suites or single tasks, sending `suite_ids` for fully selected suites and `task_ids` for the exact task set. See [ARCHITECTURE.md](ARCHITECTURE.md) for the execution lifecycle.

## Suite 1: Website Management, SEO & Google Analytics MCP

All three tasks share the `site_analytics` MCP environment. Tool findings are returned as structured JSON, and the evaluator checks both the tool trace and the final answer.

### Task `seo_mcp_audit`

Category `seo_mcp`. Required tools: `seo_get_page_audit`, `seo_get_keyword_rankings`, `seo_check_core_web_vitals`, `seo_update_meta_tags`. Up to 4 turns.

The model audits `/pricing` and reports the title, meta description, H1 and H2 issues, canonical tag, broken links, and word count. It looks up the best target keyword for `example.com`, compares mobile and desktop LCP, INP, and CLS, then submits an optimized title of at most 60 characters and a meta description between 120 and 160 characters. The final answer must quote the submitted values and use only figures returned by the tools.

Scoring checks:

- Each required tool call: up to 20 points.
- A valid meta update for `/pricing` (title length, description length, and `status: updated`): 25 points.
- The sandbox state actually mutated to the submitted values: 10 points.
- Expected figures present in the answer: up to 15 points.
- Discussion of H1, canonical, broken links, Core Web Vitals, and meta: up to 15 points.
- Explanation of at least 300 characters: 5 points.
- Numeric grounding: up to 10 points.

### Task `ga_mcp_monitoring`

Category `analytics_mcp`. Required tools: `ga_get_traffic_overview`, `ga_get_landing_pages`, `ga_get_conversion_funnel`, `ga_compare_periods`. Up to 4 turns.

The model diagnoses a conversion drop while traffic stayed steady. It calls the traffic overview and period comparison for `conversion_rate`, `sessions`, and `bounce_rate`, reads landing pages for both `last_30d` and `prev_30d`, and checks the conversion funnel for mobile and desktop. The diagnosis must cite sessions, users, bounce rate, and conversion rate for both periods; name the page and device with the regression; quote that funnel step and its drop-off; state the exact conversion rate change; and propose two fixes grounded in the figures.

Scoring checks:

- Each required tool call: up to 20 points.
- Period-scoped overview and landing-page calls: up to 9 points.
- Both funnel devices queried: up to 8 points.
- Expected figures present, including traffic, conversion, mobile pricing, and funnel values: up to 24 points.
- Diagnosis terms (mobile, pricing, checkout, conversion): up to 12 points.
- Answer of at least 500 characters: 5 points.
- Numeric grounding: up to 12 points.
- This task's rubric has an explicit maximum of **90 points**; a perfect answer receives 90.

### Task `seo_article_writing`

Category `content_seo`. Required tools: `seo_get_keyword_rankings` and `seo_get_internal_links`. Up to 2 turns.

The model writes a publication-ready English article targeting "local llm benchmarking". It must first read keyword rankings and approved internal links, then produce a `META TITLE` line of at most 60 characters, a `META DESCRIPTION` line between 120 and 160 characters, exactly one H1 containing the keyword, at least three H2 headings, at least two markdown links using only approved URLs and anchors, at least 500 words, and a fenced `application/ld+json` FAQPage object with `@context: https://schema.org`, `@type: FAQPage`, and a `mainEntity` array of at least three questions with `name` and `acceptedAnswer.text`. Invented internal URLs are not accepted.

Scoring checks:

- Both required tool calls: up to 20 points.
- Correct H1 with the target keyword: 5 points.
- At least three H2 headings: 10 points.
- Meta title length: 5 points; meta description length: 5 points.
- Approved internal links used: up to 10 points.
- Word count up to 500: 10 points.
- Valid FAQPage JSON-LD: 25 points.
- Numeric grounding: up to 10 points.

## Suite 2: Coding, UI & Technical Planning

These tasks require no tools. They test code repair, frontend implementation, and concrete system design.

### Task `coding_bug_fix`

Category `coding_bugfix`. Fixture: a `SlidingWindowRateLimiter` with real defects.

The model receives a buggy Python module and returns one complete corrected module in a single `python` fenced code block. Required behavior:

- The window is half-open. An event exactly at `now - window_seconds` has expired, so only timestamps strictly greater than the cutoff remain.
- `allow(key, now)` returns `True` and records `now` only when fewer than `limit` events are in the window. At the limit it returns `False` and records nothing.
- Both `allow` and `retry_after` prune expired events on every call so state cannot grow without bound.
- `retry_after(key, now)` returns `0.0` below the limit, otherwise `window_seconds - (now - oldest)`, never negative.
- The constructor still raises `ValueError` for non-positive `limit` or `window_seconds`, and the public API and `_events` attribute are preserved.

Scoring checks:

- A Python code block is required. No block scores 0.
- Syntax error after parsing: 10 points. Valid syntax earns a base of 20 points; the expected class and methods are required for the public-API points, not for that base.
- Public API present: 10 points.
- Five behavioral checks run in a fresh temporary directory with `python -I` and a five second timeout: 70 points, 14 per check. The checks cover constructor validation, the basic limit, the half-open boundary, stale cleanup, and retry-after calculation.
- A timeout or crash scores 0 for the subprocess portion. Prose inside the code block does not help, because the extracted module is executed directly.

### Task `coding_ui_component`

Category `coding_ui`.

The model returns one fenced code block containing a complete `ModelComparisonCard` React, TypeScript, and Tailwind CSS component. `tsx` is preferred; `typescript`, `jsx`, `ts`, or an untagged block also work. It must declare typed props (`modelName`, `provider`, `score`, `tokensPerSec`, `isSelected`, `onSelect`), use a semantic `<button>` with `onClick` and `aria-pressed`, include at least two distinct `aria-*` attributes, use a responsive CSS grid with an `sm:`, `md:`, or `lg:` breakpoint, apply dark slate or gray surface classes, show labeled metrics with units, and import only React.

Scoring checks: a code block earns a base of 15, then typed props (10), required prop names (up to 12), component name (5), distinct ARIA attributes (up to 16), button (5), click handler (5), responsive classes (10), dark surface (10), metric labels (5), and React-only self-contained imports (5, only when imports are present). The explicit maximum is **98 points**.

### Task `coding_architecture_plan`

Category `planning`.

The model writes a concrete English plan for adding scheduled recurring benchmarks and webhook alerts. It needs explicit sections for a SQLite schema with `CREATE TABLE` statements for schedules, runs, and webhook delivery attempts; REST endpoints with methods, paths, bodies, responses, and status codes for create, list, update, delete, and trigger-now; a background worker with polling, a SQLite lock or lease, queue ordering, and the strict sequential guarantee; an idempotency key with duplicate suppression; a retry policy with exact intervals, maximum attempts, and retryable failures; and edge cases including downtime, overlapping triggers, unload failures, unreachable webhooks, and clock changes. At least one SQL block and one JSON example are required.

Scoring checks: six named sections (up to 48), `CREATE TABLE` present (10), a valid JSON block (10), numeric policy details (12), a statement of the sequential guarantee (5), and an answer of at least 1200 characters (5). The explicit maximum is **90 points**. Vague high-level prose is not sufficient.

## Suite 3: Ideation & Product Strategy

### Task `ideation_growth`

Category `ideation`. No tools.

The model produces exactly five distinct growth and product experiments for an open-source local AI developer tool. Each numbered item needs a `Name`, a `Hypothesis` with expected direction and magnitude, an `Implementation scope` naming files, surfaces, or channels plus estimated engineering days, a `Primary KPI` with baseline and target, and an `Impact vs effort` ranking from 1 to 5 with a one-line justification. The five ideas must use different acquisition, activation, or retention loops, total at least 400 words in English, and avoid repeated hypothesis wording.

Scoring checks: numbered items (up to 20), the four labeled fields (up to 16), five distinct names (10), at least five distinctive numbers (10), word count up to 400 (10), rankings 1 through 5 present (10), and an engineering-day estimate (10). The explicit maximum is **96 points**.

## Suite 4: Multi-Tool Calling & Orchestration

### Task `multi_tool_chain`

Category `multi_tool`. Tool environment `multi_tool`. Required tools: `crm_lookup_customer`, `billing_check_invoice`, `db_run_readonly_query`, `ga_query_funnel`, `calendar_schedule_review`, `slack_post_alert`. Up to 5 turns. The sandbox exposes ten tools in total; the other four are `seo_audit_page`, `cms_publish_post`, `email_send_campaign`, and `webhook_dispatch`.

The model resolves a churn alert for account `ACC-1042` (Northwind Labs), invoice `INV-8821`. Mandatory steps: look up the customer and report status, MRR, health score, and renewal date; check the invoice amount and days overdue; query the database with a guessed table name, then read the schema hint from an error and self-correct to `accounts` or `subscriptions` without repeating the invalid table; identify the largest funnel drop-off for mobile; schedule a recovery review with an ISO datetime and at least one attendee; and post a grounded alert to `#revenue-alerts`. The final synthesis must quote exact values and describe how the tool error was recovered.

Scoring checks:

- Each required tool call: up to 30 points.
- Correct CRM parameters and result: 5 points; correct invoice parameters and result: 5 points.
- Error recovery after an invalid database query: 10 points, or 6 when a valid query occurs without the hint correction.
- Calendar event scheduled with datetime and attendees: 8 points; Slack alert posted to the right channel: 4 points.
- Expected figures in the answer: up to 20 points.
- Synthesis terms (customer name, account ID, recovery, checkout): up to 8 points.
- Numeric grounding: up to 10 points.

## Suite 5: System 1 Decision Models (Noul, Choice & Score)

These three tasks require no tools. Each one sends a realistic support or incident state plus a set of decision questions to the model in a single request, then parses the returned JSON answers and compares them with fixed expected decisions. Decisions are `noul` probabilities, `choice` criterion keys, or ordinal `score` levels.

Any Ollama System 1 decision model served at `/v1/systemone` runs these tasks natively. If discovery did not advertise the `decision` capability, the tool detects Ollama's HTTP 400 rejection of `/api/chat` and automatically retries through `/v1/systemone`. System 2 chat models from Ollama and LM Studio run the same tasks through their chat APIs and return the decisions as one structured JSON object.

### Task `s1_noul_policy_triage`

Category `system1_noul`. Four `noul` true/false probability judgments about a duplicate charge and exposed API key: `is_refund_request`, `contains_secret_or_pii`, `is_billing_duplicate`, and `is_feature_request`.

Scoring checks: decision accuracy and threshold calibration up to 75 points; valid `noul` schema with calibrated confidence up to 25 points.

### Task `s1_choice_intent_routing`

Category `system1_choice`. Three `choice` decisions about a site incident (38% organic traffic drop, 4.8s LCP, canonical pointing to localhost): `route_owner`, `primary_mcp_tool`, and `escalation_target`.

Scoring checks: exact criterion key matches up to 75 points; valid `choice` schema with a probability distribution up to 25 points.

### Task `s1_score_severity_grading`

Category `system1_score`. Two ordinal `score` decisions about a checkout outage returning HTTP 500 for all card payments since 09:15 UTC while conversion fell from 3.4% to 0.0%: `outage_severity` and `revenue_impact`, both on 0–3 scales.

Scoring checks: numeric proximity to the target severity levels up to 75 points; valid `score` schema with bounded level values up to 25 points.

## Suite 6: 3D Graphics (Three.js + GSAP) & Blender MCP

Three tasks cover web-based 3D scenes and a tool-driven Blender scene. The two Three.js tasks accept fenced `tsx`, `ts`, `jsx`, `js`, and `html` code blocks; the Blender task runs against a built-in in-memory MCP sandbox.

### Task `threejs_gsap_card`

Category `scene_3d_web`. Small task. No tools; one turn.

The model returns one self-contained code block that creates a `Scene`, a `PerspectiveCamera`, and a `WebGLRenderer`, builds a single hero mesh with a geometry, a material, and a light, animates a transform with `gsap.to()` or `gsap.timeline()` using an explicit duration and easing, drives rendering with `requestAnimationFrame`, handles resize, and cleans up with `dispose()` plus listener and animation-frame teardown. No external asset files are allowed.

Scoring checks: a web code block, Three.js scene/camera/renderer/mesh/light, GSAP tween/timeline, duration/ease/transform references, and the render-loop, resize, and cleanup hooks.

### Task `threejs_gsap_stage`

Category `scene_3d_web`. Medium task. No tools; one turn.

The model returns one code block with a `THREE.Group` of at least three distinct primitives, OrbitControls or an explicit multi-angle camera rig, a `Raycaster` with a pointer event that highlights the picked mesh, a sequenced `gsap.timeline()` that transitions both the camera and the group/meshes, a `requestAnimationFrame` loop, and full teardown (geometry/material/renderer `dispose()`, cancelled animation frame, removed listeners, killed timeline).

Scoring checks: code depth, distinct primitives, group/lighting/controls, raycast picking and feedback, timeline with camera and mesh transitions, and cleanup hooks.

### Task `blender_mcp_scene`

Category `blender_mcp`. Medium task. Tool environment `blender_mcp`; all six tools are required; up to 5 turns.

The sandbox is built-in `BlenderMcpEnv`, a deterministic in-memory Blender scene with **no external Blender installation needed**. Nothing is installed or downloaded: the model calls six MCP tools against inspectable scene state — `blender_get_scene_info`, `blender_create_object`, `blender_set_material`, `blender_set_camera_and_light`, `blender_animate_keyframe`, and `blender_render_preview`.

The model inspects the starting scene, creates a plane backdrop and a torus or UV-sphere hero, binds a PBR material with a `#RRGGBB` color and metallic/roughness values, aims the camera at the hero and configures the key light, records a keyframe clip, and renders a preview. The final English answer must quote only values the tools returned.

Scoring checks: each required tool call, live scene mutation (created objects, bound material, updated camera target, recorded keyframes, rendered preview), summary terms, and numeric grounding.

## How scoring works

All evaluators live in `backend/app/benchmarks/evaluator.py` and return an `Evaluation` with `score`, `max_score`, `passed`, and a detailed `breakdown`. The runner stores the breakdown and tool trace with each result, so a reviewer can see which criterion failed.

A few shared mechanisms matter:

- **Code blocks**: fenced blocks are extracted by language tag. The bugfix needs `python`; the JSON-LD task needs `application/ld+json`. The UI task prefers `tsx` and also accepts `typescript`, `jsx`, `ts`, or an untagged block. The Three.js tasks accept `tsx`, `ts`, `jsx`, `js`, and `html`.
- **Distinctive numbers**: a claim is a number with at least three characters or a decimal point. Commas and trailing zeros are normalized.
- **Grounding ratio**: the evaluator collects numeric values only from tool results returned in the run's trace, including percentage and comma-formatted variants, and divides the number of grounded claims by all distinctive claims in the answer. Static fixture values a tool did not return are never credited. An answer with no numeric claims scores zero on grounding.
- **Per-task maxima**: most rubrics total 100, but `ga_mcp_monitoring` and `coding_architecture_plan` cap at 90, `ideation_growth` at 96, and `coding_ui_component` at 98. The evaluator returns the explicit cap for each task and scores are never normalized above it.
- **Pass threshold**: `score >= 60.0`. A failed inference can still produce a stored result with a zero score and an error, so runs remain auditable.
- **Fallback scorer**: a newly added task without a dedicated evaluator gets a simple word-count score so the pipeline still produces bounded feedback.

The "When to Use Each Model" advisor uses the newest result per model and task to name category winners and summarize each model's strengths and weaknesses. The leaderboard and both CSV exports use the same stored results. Changing a prompt or rubric changes the comparison baseline, so re-run all models after such a change and note it in your pull request.
