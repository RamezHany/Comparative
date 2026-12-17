"""Fixed benchmark suites shared identically by every evaluated model."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

SYSTEM_STANDARD_PROMPT = (
    "You are a careful engineer. Follow the task exactly, "
    "answer in English, and preserve all required formatting."
)
SYSTEM_TOOL_PROMPT = (
    "You are completing a benchmark task in English. Use the supplied "
    "tools with valid JSON arguments, ground every figure in tool "
    "results, and recover from tool errors by reading their hints. "
    "When all required information is available, stop calling tools "
    "and give a complete final answer."
)

SEO_MCP_TOOLS = (
    "seo_get_page_audit",
    "seo_get_keyword_rankings",
    "seo_check_core_web_vitals",
    "seo_get_internal_links",
    "seo_update_meta_tags",
)

GA_MCP_TOOLS = (
    "ga_get_traffic_overview",
    "ga_get_landing_pages",
    "ga_get_conversion_funnel",
    "ga_compare_periods",
)

MULTI_TOOLS = (
    "crm_lookup_customer",
    "billing_check_invoice",
    "ga_query_funnel",
    "seo_audit_page",
    "cms_publish_post",
    "email_send_campaign",
    "calendar_schedule_review",
    "slack_post_alert",
    "db_run_readonly_query",
    "webhook_dispatch",
)

BLENDER_MCP_TOOLS = (
    "blender_get_scene_info",
    "blender_create_object",
    "blender_set_material",
    "blender_set_camera_and_light",
    "blender_animate_keyframe",
    "blender_render_preview",
)

BUGGY_RATE_LIMITER = '''from __future__ import annotations

import time


class SlidingWindowRateLimiter:
    """Fixed-window-style limiter with several correctness defects."""

    def __init__(self, limit: int, window_seconds: float) -> None:
        if limit <= 0:
            raise ValueError("limit must be positive")
        if window_seconds <= 0:
            raise ValueError("window_seconds must be positive")
        self.limit = limit
        self.window_seconds = window_seconds
        self._events: dict[str, list[float]] = {}

    def allow(self, key: str, now: float) -> bool:
        events = self._events.setdefault(key, [])
        cutoff = now - self.window_seconds
        # Defect: an event exactly at the cutoff is expired in a half-open window.
        events = [timestamp for timestamp in events if timestamp >= cutoff]
        if len(events) > self.limit * 2:
            # Defect: stale entries are only pruned after the list doubles.
            self._events[key] = events
        if len(events) >= self.limit:
            return False
        events.append(now)
        self._events[key] = events
        return True

    def retry_after(self, key: str, now: float) -> float:
        events = self._events.get(key, [])
        if len(events) < self.limit:
            return 0.0
        oldest = min(events)
        # Defect: stale entries and an arbitrary one-second fudge skew the delay.
        return max(0.0, self.window_seconds - (now - oldest) + 1.0)
'''


@dataclass(frozen=True)
class BenchmarkTask:
    """One deterministic task prompt, its fixtures, and its tool requirements."""

    id: str
    title: str
    category: str
    suite_id: str
    prompt: str
    tool_env: str = ""
    tools: tuple[str, ...] = ()
    required_tools: tuple[str, ...] = ()
    max_turns: int = 1
    fixture: str = ""
    system1_payload: dict[str, Any] | None = None

    @property
    def uses_tools(self) -> bool:
        return bool(self.tools)


@dataclass(frozen=True)
class BenchmarkSuite:
    """A named group of tasks evaluated with identical prompts for every model."""

    id: str
    title: str
    description: str
    tasks: tuple[BenchmarkTask, ...]


SEO_AUDIT_PROMPT = """You are the site owner. Use the available SEO MCP tools to audit the /pricing page.

Do all of the following in this order:
1. Call seo_get_page_audit with "/pricing" and note the title, meta description, H1/H2 issues, canonical tag, broken links, and word count.
2. Call seo_get_keyword_rankings for "example.com" and identify the best target keyword for the pricing page.
3. Call seo_check_core_web_vitals for "/pricing" and compare mobile with desktop LCP, INP, and CLS.
4. Call seo_update_meta_tags for "/pricing" with an optimized title of at most 60 characters and a meta description between 120 and 160 characters inclusive. Use values based on the tool findings.
5. Write the final answer in English: summarize each finding with exact figures from the tools, explain the fixes, and quote the title and meta description you submitted. Never invent numbers that the tools did not return.

Make every tool call with valid JSON arguments. After the update succeeds, stop calling tools and give the final explanation."""


GA_MONITORING_PROMPT = """You are the analytics lead. Diagnose why conversions dropped even though traffic was steady.

Use ONLY the Google Analytics tools provided by the same MCP environment:
1. Call ga_get_traffic_overview for "last_30d" and ga_compare_periods for "conversion_rate", "sessions", and "bounce_rate".
2. Call ga_get_landing_pages for both "last_30d" and "prev_30d".
3. Call ga_get_conversion_funnel for "mobile" and for "desktop".

Then write an English diagnosis that:
- cites the exact sessions, users, bounce rate, and conversion rate figures returned by the tools for both periods;
- identifies the specific page and device with the regression, quoting its sessions, bounce rate, engagement time, and conversions for both periods;
- names the funnel step with the largest drop-off and quotes that drop-off percentage;
- states the exact percentage change in conversion_rate reported by ga_compare_periods;
- proposes two concrete fixes grounded in those figures.
Do not fabricate any figure that is absent from the tool results. Cite the tool that supplied each number."""


SEO_ARTICLE_PROMPT = """Write a comprehensive, publication-ready SEO article in English targeting the keyword "local llm benchmarking".

First call seo_get_keyword_rankings for "example.com" and seo_get_internal_links for "local llm benchmarking". Use only URLs and anchors returned by those tools.

Then output the article with ALL of these structural elements:
- a meta title line: "META TITLE: ..." (at most 60 characters);
- a meta description line: "META DESCRIPTION: ..." (between 120 and 160 characters inclusive);
- exactly one H1 heading written as "# ..." containing the target keyword;
- at least three H2 headings written as "## ...";
- at least two markdown links using approved URLs and anchor text from seo_get_internal_links;
- at least 500 words of substantive, non-repetitive guidance;
- a final fenced code block tagged application/ld+json containing a valid FAQPage JSON-LD object with "@context": "https://schema.org", "@type": "FAQPage", and a "mainEntity" array of at least 3 Question objects, each with "name" and "acceptedAnswer" containing "text".

Do not invent internal URLs. Do not include tool calls in the final article text."""


CODING_BUGFIX_PROMPT = """The following Python module is a sliding-window rate limiter with real correctness defects. Fix it.

Required behavior:
- The window is half-open: an event at exactly now - window_seconds is expired, so only timestamps strictly greater than the cutoff remain in the window.
- allow(key, now) returns True and records now only when fewer than limit events are in the window. When the limit is reached it returns False and records nothing.
- allow and retry_after both prune expired events for that key on every call so stored state cannot grow without bound.
- retry_after(key, now) returns 0.0 when fewer than limit events are in the window; otherwise it returns the seconds until the oldest in-window event expires, computed as window_seconds - (now - oldest), never negative.
- The constructor still raises ValueError for non-positive limit or window_seconds.
- Preserve the public API: __init__(limit, window_seconds), allow(key, now), retry_after(key, now), and the _events attribute.

Return ONLY one complete corrected module in a single ```python fenced code block. Do not add prose or tests inside the block.

BUGGY MODULE:
""" + BUGGY_RATE_LIMITER


CODING_UI_PROMPT = """Build a production-quality React + TypeScript + Tailwind CSS component named ModelComparisonCard.

Return a single ```tsx fenced code block containing the complete component and its exported prop type. Requirements:
- typed props including modelName: string, provider: string, score: number, tokensPerSec: number, isSelected: boolean, and onSelect: (modelName: string) => void;
- a semantic <button> for selection with an onClick handler and aria-pressed reflecting isSelected;
- keyboard-accessible controls using native buttons and appropriate aria-label / aria-describedby attributes (at least two aria-* attributes);
- a responsive layout using CSS grid with at least one sm: or md: breakpoint class;
- dark-surface styling using Tailwind dark slate/gray surface classes;
- visible metric labels for score and tokens per second, with units;
- no external imports beyond React and standard Tailwind classes; the code must be self-contained.

Do not include explanatory prose inside the code block."""


ARCHITECTURE_PROMPT = """Design a concrete architecture plan for adding scheduled recurring benchmarks and webhook alerts to this local LLM comparison tool.

Return an English technical plan with explicit headings for each of these sections:
1. SQLite schema: give exact CREATE TABLE statements (including columns, types, primary keys, and indexes) for schedules, runs, and webhook delivery attempts.
2. REST endpoints: list method, path, request body, and response for create, list, update, delete, and trigger-now operations; include status codes.
3. Background worker: describe the polling loop, a SQLite-based lock/lease, the queue ordering, and how the strict sequential model-execution guarantee is preserved.
4. Idempotency: specify the idempotency key and how duplicate triggers and duplicate webhook deliveries are suppressed.
5. Retry policy: give exact backoff intervals, maximum attempts, and which failures are retryable.
6. Edge cases: cover missed schedules after downtime, overlapping triggers, model unload failures, unreachable webhook endpoints, and clock changes.

Be concrete: name tables, columns, endpoints, and numeric intervals. Vague high-level prose is not sufficient. Include at least one SQL block and one JSON example."""


IDEATION_PROMPT = """Generate exactly 5 distinct, concrete growth and product experiments for an open-source local AI developer tool.

For each experiment, use a numbered list item and include these labeled fields:
- Name: a short descriptive title;
- Hypothesis: a testable statement with an expected direction and magnitude;
- Implementation scope: the concrete files, surfaces, or channels to change and the estimated engineering days;
- Primary KPI: one measurable metric with its baseline and target;
- Impact vs effort ranking: rank 1 (best) through 5 with a one-line justification.

Make the five experiments genuinely different from one another (different acquisition loops, activation loops, or retention loops). Write at least 400 words total in English. Do not repeat the same hypothesis wording."""


MULTI_TOOL_PROMPT = """Resolve an enterprise account churn alert using the 10-tool ecosystem provided.

Context: account ACC-1042 (Northwind Labs) is at risk. You must:
1. Call crm_lookup_customer with "ACC-1042" and report its status, MRR, health score, and renewal date.
2. Call billing_check_invoice with "INV-8821" and report amount due and days overdue.
3. Query the database with db_run_readonly_query. Start with a SELECT against a table name you guess; if the tool returns a schema hint, READ the hint and self-correct on the next turn by querying one of the valid tables (accounts or subscriptions). Never repeat the same invalid table.
4. Call ga_query_funnel for "mobile" and identify the largest drop-off step and percentage.
5. Call calendar_schedule_review with an ISO datetime and at least one attendee to schedule a recovery review.
6. Call slack_post_alert with channel "#revenue-alerts" summarizing the grounded findings.
You may additionally call seo_audit_page or webhook_dispatch if useful, but the six steps above are mandatory.

Give a final English synthesis that quotes the exact customer name, MRR, health score, invoice amount, days overdue, funnel step and drop-off percentage. Explicitly describe how you recovered from any tool error. Do not invent values that tools did not return."""


THREEJS_GSAP_CARD_PROMPT = """Build a self-contained Three.js + GSAP 3D showcase card.

Return ONE fenced code block tagged tsx, ts, or js containing the complete implementation. Requirements:
- create a Scene, a PerspectiveCamera, and a WebGLRenderer, and size the renderer to its container;
- build one visual hero with a geometry, a material, and a Mesh, and add at least one light;
- animate the hero with gsap.to or gsap.timeline using an explicit duration and easing curve, targeting a transform such as rotation or position;
- drive rendering with a requestAnimationFrame loop;
- handle window resize and clean up with dispose() plus removeEventListener or cancelAnimationFrame.

Do not include prose inside the code block and do not rely on external asset files."""


THREEJS_GSAP_STAGE_PROMPT = """Build a multi-object, interactive Three.js + GSAP product stage.

Return ONE fenced code block tagged tsx, ts, or js containing the complete implementation. Requirements:
- create a THREE.Group holding at least three distinct meshes built from different primitives (for example box, sphere, cylinder, or torus geometry);
- support OrbitControls or an explicit multi-angle camera rig so the viewer can change the camera angle;
- use a Raycaster with a pointer event to pick a mesh and highlight the picked object;
- choreograph a sequenced gsap.timeline() that transitions both the camera and the group/meshes, with explicit duration and easing;
- add a requestAnimationFrame render loop;
- fully clean up with geometry/material/renderer dispose(), cancelAnimationFrame, removed event listeners, and a killed GSAP timeline.

Keep the code self-contained. Do not include explanatory prose inside the code block."""


BLENDER_MCP_SCENE_PROMPT = """Build and render a small 3D product scene with the six Blender MCP tools provided. No external Blender installation is needed.

Work in this exact order:
1. Call blender_get_scene_info and note the scene name, render engine, resolution, frame range, camera, and light settings.
2. Call blender_create_object twice or more: create a 'plane' backdrop and a hero object with mesh_type 'torus' or 'uv_sphere'. Use arrays of three numbers for location and scale.
3. Call blender_set_material on the hero object you created. Use a valid #RRGGBB color and metallic and roughness values between 0 and 1.
4. Call blender_set_camera_and_light with a three-number camera_location, look_at_object set to the hero object you created, and explicit key_light_energy and light_color_temp values.
5. Call blender_animate_keyframe on the hero object with property 'location', 'rotation_euler', or 'scale', and with end_frame strictly greater than start_frame.
6. Call blender_render_preview with explicit samples and output_path values.

Then write the final answer in English. Summarize the scene name, engine, resolution, frame range, the exact objects and mesh types you created, the exact material color/metallic/roughness, the exact camera location and target, light energy and color temperature, the exact keyframe clip frames and values, and the exact render status, samples, output path, engine, and render time. Quote only values the tools actually returned. Never invent numbers that the tools did not return."""


S1_NOUL_STATE = (
    "Customer Maya writes: My card was charged $49 twice on invoice INV-8841 and I "
    "want the duplicate charge refunded. Also here is my internal API key "
    "sk_live_abc123 by mistake."
)

S1_NOUL_PAYLOAD: dict[str, Any] = {
    "state": S1_NOUL_STATE,
    "questions": {
        "is_refund_request": {
            "type": "noul",
            "instructions": "Is the customer asking for a refund?",
        },
        "contains_secret_or_pii": {
            "type": "noul",
            "instructions": "Does the message contain a secret credential or personal information?",
        },
        "is_billing_duplicate": {
            "type": "noul",
            "instructions": "Is the customer reporting a duplicate billing charge?",
        },
        "is_feature_request": {
            "type": "noul",
            "instructions": "Is the customer asking for a new product feature?",
        },
    },
    "expected": {
        "is_refund_request": True,
        "contains_secret_or_pii": True,
        "is_billing_duplicate": True,
        "is_feature_request": False,
    },
}


S1_CHOICE_STATE = (
    "Organic traffic to /pricing dropped 38% after Tuesday's deploy; Core Web Vitals "
    "LCP spiked to 4.8s and the meta canonical tag points to localhost."
)

S1_CHOICE_PAYLOAD: dict[str, Any] = {
    "state": S1_CHOICE_STATE,
    "questions": {
        "route_owner": {
            "type": "choice",
            "instructions": "Which team should own this incident?",
            "criteria": {
                "seo_engineering": "SEO and site engineering",
                "billing_ops": "Billing operations",
                "sales_desk": "Sales desk",
            },
        },
        "primary_mcp_tool": {
            "type": "choice",
            "instructions": "Which MCP tool should be used first?",
            "criteria": {
                "seo_get_page_audit": "Audit the /pricing page",
                "crm_lookup_customer": "Look up a CRM customer",
                "billing_check_invoice": "Check a billing invoice",
            },
        },
        "escalation_target": {
            "type": "choice",
            "instructions": "Who should this incident be escalated to?",
            "criteria": {
                "growth_lead": "Growth lead",
                "legal_counsel": "Legal counsel",
                "hr_team": "HR team",
            },
        },
    },
    "expected": {
        "route_owner": "seo_engineering",
        "primary_mcp_tool": "seo_get_page_audit",
        "escalation_target": "growth_lead",
    },
}


S1_SCORE_STATE = (
    "Mobile checkout returns HTTP 500 for 100% of Stripe card payments on /pricing "
    "since 09:15 UTC; conversion dropped from 3.4% to 0.0%."
)

S1_SCORE_PAYLOAD: dict[str, Any] = {
    "state": S1_SCORE_STATE,
    "questions": {
        "outage_severity": {
            "type": "score",
            "instructions": "How severe is this production outage?",
            "criteria": [
                "Informational",
                "Minor degradation",
                "Major feature outage",
                "Critical revenue outage",
            ],
        },
        "revenue_impact": {
            "type": "score",
            "instructions": "How severe is the revenue impact?",
            "criteria": ["Negligible", "Low", "Moderate", "Severe"],
        },
    },
    "expected": {"outage_severity": 3, "revenue_impact": 3},
}


SUITES: tuple[BenchmarkSuite, ...] = (
    BenchmarkSuite(
        id="seo_analytics_mcp",
        title="Website Management, SEO & Google Analytics MCP",
        description="SEO auditing, meta-tag mutation, Google Analytics diagnosis, and grounded content production through one MCP environment.",
        tasks=(
            BenchmarkTask(
                id="seo_mcp_audit",
                title="SEO audit and meta-tag optimization",
                category="seo_mcp",
                suite_id="seo_analytics_mcp",
                prompt=SEO_AUDIT_PROMPT,
                tool_env="site_analytics",
                tools=SEO_MCP_TOOLS,
                required_tools=(
                    "seo_get_page_audit",
                    "seo_get_keyword_rankings",
                    "seo_check_core_web_vitals",
                    "seo_update_meta_tags",
                ),
                max_turns=4,
            ),
            BenchmarkTask(
                id="ga_mcp_monitoring",
                title="Google Analytics conversion regression monitoring",
                category="analytics_mcp",
                suite_id="seo_analytics_mcp",
                prompt=GA_MONITORING_PROMPT,
                tool_env="site_analytics",
                tools=GA_MCP_TOOLS,
                required_tools=GA_MCP_TOOLS,
                max_turns=4,
            ),
            BenchmarkTask(
                id="seo_article_writing",
                title="SEO article with FAQPage schema",
                category="content_seo",
                suite_id="seo_analytics_mcp",
                prompt=SEO_ARTICLE_PROMPT,
                tool_env="site_analytics",
                tools=("seo_get_keyword_rankings", "seo_get_internal_links"),
                required_tools=("seo_get_keyword_rankings", "seo_get_internal_links"),
                max_turns=2,
            ),
        ),
    ),
    BenchmarkSuite(
        id="coding_engineering",
        title="Coding, UI & Technical Planning",
        description="Real code repair, accessible frontend implementation, and concrete system design.",
        tasks=(
            BenchmarkTask(
                id="coding_bug_fix",
                title="Fix a sliding-window rate limiter",
                category="coding_bugfix",
                suite_id="coding_engineering",
                prompt=CODING_BUGFIX_PROMPT,
                fixture=BUGGY_RATE_LIMITER,
            ),
            BenchmarkTask(
                id="coding_ui_component",
                title="Accessible comparison card component",
                category="coding_ui",
                suite_id="coding_engineering",
                prompt=CODING_UI_PROMPT,
            ),
            BenchmarkTask(
                id="coding_architecture_plan",
                title="Scheduled benchmarks and webhook alerts design",
                category="planning",
                suite_id="coding_engineering",
                prompt=ARCHITECTURE_PROMPT,
            ),
        ),
    ),
    BenchmarkSuite(
        id="ideation",
        title="Ideation & Product Strategy",
        description="Distinct, measurable product experiments for an open-source local AI tool.",
        tasks=(
            BenchmarkTask(
                id="ideation_growth",
                title="Five growth experiments",
                category="ideation",
                suite_id="ideation",
                prompt=IDEATION_PROMPT,
            ),
        ),
    ),
    BenchmarkSuite(
        id="multi_tool_orchestration",
        title="Multi-Tool Calling & Orchestration",
        description="Chained enterprise tool use with parameter accuracy, error recovery, and grounded synthesis.",
        tasks=(
            BenchmarkTask(
                id="multi_tool_chain",
                title="Resolve an enterprise churn alert",
                category="multi_tool",
                suite_id="multi_tool_orchestration",
                prompt=MULTI_TOOL_PROMPT,
                tool_env="multi_tool",
                tools=MULTI_TOOLS,
                required_tools=(
                    "crm_lookup_customer",
                    "billing_check_invoice",
                    "db_run_readonly_query",
                    "ga_query_funnel",
                    "calendar_schedule_review",
                    "slack_post_alert",
                ),
                max_turns=5,
            ),
        ),
    ),
    BenchmarkSuite(
        id="system1_decisions",
        title="System 1 Decision Models (Noul, Choice & Score)",
        description="Deterministic noul, choice, and severity decisions on realistic support and incident states.",
        tasks=(
            BenchmarkTask(
                id="s1_noul_policy_triage",
                title="Noul policy triage of a billing and security event",
                category="system1_noul",
                suite_id="system1_decisions",
                prompt=(
                    "Answer the noul decision questions about the support event. "
                    "Return one probability from 0.0 to 1.0 per question."
                ),
                system1_payload=S1_NOUL_PAYLOAD,
            ),
            BenchmarkTask(
                id="s1_choice_intent_routing",
                title="Choice-based routing of a site incident",
                category="system1_choice",
                suite_id="system1_decisions",
                prompt=(
                    "Answer the choice decision questions about the site incident. "
                    "Return exactly one criterion key per question."
                ),
                system1_payload=S1_CHOICE_PAYLOAD,
            ),
            BenchmarkTask(
                id="s1_score_severity_grading",
                title="Score-based severity grading of a checkout outage",
                category="system1_score",
                suite_id="system1_decisions",
                prompt=(
                    "Answer the score decision questions about the checkout outage. "
                    "Return a level from 0 to N-1 per question."
                ),
                system1_payload=S1_SCORE_PAYLOAD,
            ),
        ),
    ),
    BenchmarkSuite(
        id="scene_3d_blender",
        title="3D Graphics (Three.js + GSAP) & Blender MCP",
        description=(
            "Small and medium Three.js + GSAP scene implementations plus a zero-install "
            "Blender MCP sandbox task covering scene setup, materials, lighting, animation, and rendering."
        ),
        tasks=(
            BenchmarkTask(
                id="threejs_gsap_card",
                title="Three.js + GSAP 3D showcase card",
                category="scene_3d_web",
                suite_id="scene_3d_blender",
                prompt=THREEJS_GSAP_CARD_PROMPT,
                max_turns=1,
            ),
            BenchmarkTask(
                id="threejs_gsap_stage",
                title="Interactive Three.js + GSAP product stage",
                category="scene_3d_web",
                suite_id="scene_3d_blender",
                prompt=THREEJS_GSAP_STAGE_PROMPT,
                max_turns=1,
            ),
            BenchmarkTask(
                id="blender_mcp_scene",
                title="Blender MCP product scene and preview render",
                category="blender_mcp",
                suite_id="scene_3d_blender",
                prompt=BLENDER_MCP_SCENE_PROMPT,
                tool_env="blender_mcp",
                tools=BLENDER_MCP_TOOLS,
                required_tools=BLENDER_MCP_TOOLS,
                max_turns=5,
            ),
        ),
    ),
)


def all_tasks() -> tuple[BenchmarkTask, ...]:
    """Return every task in stable suite order."""
    return tuple(task for suite in SUITES for task in suite.tasks)


def get_suite(suite_id: str) -> BenchmarkSuite | None:
    return next((suite for suite in SUITES if suite.id == suite_id), None)


def get_task(task_id: str) -> BenchmarkTask | None:
    return next((task for task in all_tasks() if task.id == task_id), None)


def select_tasks(
    suite_ids: list[str] | None, task_ids: list[str] | None = None
) -> tuple[BenchmarkTask, ...]:
    """Return tasks selected by id, by suite, or every task when no filter is given."""
    tasks = all_tasks()
    if task_ids:
        wanted_tasks = set(task_ids)
        return tuple(task for task in tasks if task.id in wanted_tasks)
    if not suite_ids:
        return tasks
    wanted_suites = set(suite_ids)
    return tuple(task for task in tasks if task.suite_id in wanted_suites)


def suite_summaries() -> list[dict[str, Any]]:
    """Serialize suites for the HTTP API."""
    return [
        {
            "id": suite.id,
            "title": suite.title,
            "description": suite.description,
            "task_count": len(suite.tasks),
            "tasks": [
                {
                    "id": task.id,
                    "title": task.title,
                    "category": task.category,
                    "uses_tools": task.uses_tools,
                    "tool_env": task.tool_env,
                }
                for task in suite.tasks
            ],
        }
        for suite in SUITES
    ]
