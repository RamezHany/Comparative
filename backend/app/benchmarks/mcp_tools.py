"""Deterministic in-memory MCP sandboxes for SEO, Analytics, enterprise tools, and Blender."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from copy import deepcopy
from dataclasses import dataclass
from typing import Any

Handler = Callable[[dict[str, Any]], dict[str, Any]]


@dataclass(frozen=True)
class ToolSpec:
    """One OpenAI function-calling tool definition and its in-memory handler."""

    name: str
    description: str
    parameters: dict[str, Any]

    def schema(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


def _string_property(description: str) -> dict[str, Any]:
    return {"type": "string", "description": description}


def _schema(properties: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": properties,
        "required": required,
        "additionalProperties": False,
    }


def _vector_property(description: str) -> dict[str, Any]:
    return {
        "type": "array",
        "items": {"type": "number"},
        "description": description,
    }


def _number_property(
    description: str, *, minimum: float | None = None, maximum: float | None = None
) -> dict[str, Any]:
    result: dict[str, Any] = {"type": "number", "description": description}
    if minimum is not None:
        result["minimum"] = minimum
    if maximum is not None:
        result["maximum"] = maximum
    return result


def _pct_delta(current: float, previous: float) -> float:
    if previous == 0:
        return 0.0
    return round((current - previous) / abs(previous) * 100.0, 2)


def _finite_number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _unit_number(value: Any) -> float | None:
    number = _finite_number(value)
    return number if number is not None and 0.0 <= number <= 1.0 else None


def _vector3(value: Any) -> list[float] | None:
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        return None
    components: list[float] = []
    for component in value:
        number = _finite_number(component)
        if number is None:
            return None
        components.append(number)
    return components


def _animation_value(value: Any) -> float | list[float] | None:
    number = _finite_number(value)
    return number if number is not None else _vector3(value)


def _color_hex(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if re.fullmatch(r"#[0-9a-fA-F]{6}", text):
        return text.lower()
    if re.fullmatch(r"#[0-9a-fA-F]{3}", text):
        return "#" + "".join(char * 2 for char in text[1:]).lower()
    return None


class ToolEnvironment:
    """Base class exposing registered tools as schemas and safe execute calls."""

    def __init__(self, name: str) -> None:
        self.name = name
        self._specs: dict[str, ToolSpec] = {}
        self._handlers: dict[str, Handler] = {}

    def register(self, spec: ToolSpec, handler: Handler) -> None:
        self._specs[spec.name] = spec
        self._handlers[spec.name] = handler

    @property
    def tools(self) -> list[dict[str, Any]]:
        return [spec.schema() for spec in self._specs.values()]

    @property
    def tool_names(self) -> set[str]:
        return set(self._specs)

    def has_tool(self, name: str) -> bool:
        return name in self._handlers

    async def execute(
        self,
        name: str,
        arguments: Mapping[str, Any] | None = None,
        allowed: set[str] | None = None,
    ) -> dict[str, Any]:
        """Execute a tool, returning an error payload instead of raising."""
        if allowed is not None and name not in allowed:
            return {"ok": False, "error": f"Unavailable tool '{name}' for this task."}
        handler = self._handlers.get(name)
        if handler is None:
            available = ", ".join(sorted(self._handlers))
            return {
                "ok": False,
                "error": f"Unknown tool '{name}'. Available tools: {available}",
            }
        try:
            return handler(dict(arguments or {}))
        except (KeyError, TypeError, ValueError) as exc:
            return {"ok": False, "error": f"Invalid arguments for {name}: {exc}"}


class SiteAnalyticsMcpEnv(ToolEnvironment):
    """Website SEO and Google Analytics tools under a single MCP environment."""

    PAGES: dict[str, dict[str, Any]] = {
        "/": {
            "url": "/",
            "title": "Local LLM Benchmark | Compare Ollama and LM Studio",
            "meta_description": (
                "Benchmark local LLMs side by side with real speed, quality, memory, "
                "and tool-calling measurements from your own hardware."
            ),
            "h1_count": 1,
            "h2_count": 4,
            "h2_issues": [],
            "canonical": "https://example.com/",
            "broken_links": [],
            "word_count": 640,
        },
        "/pricing": {
            "url": "/pricing",
            "title": "Pricing",
            "meta_description": "See our prices.",
            "h1_count": 2,
            "h2_count": 1,
            "h2_issues": [
                "Only one H2 heading; add at least three keyword-focused H2 sections."
            ],
            "canonical": None,
            "broken_links": ["/plan/legacy", "/docs/retired-api"],
            "word_count": 412,
        },
        "/blog/local-llm-guide": {
            "url": "/blog/local-llm-guide",
            "title": "The Local LLM Benchmarking Guide",
            "meta_description": (
                "A practical guide to measuring local language models across quality, "
                "latency, memory, and tool calling on consumer hardware."
            ),
            "h1_count": 1,
            "h2_count": 6,
            "h2_issues": [],
            "canonical": "https://example.com/blog/local-llm-guide",
            "broken_links": [],
            "word_count": 1840,
        },
    }

    KEYWORDS: tuple[dict[str, Any], ...] = (
        {
            "keyword": "local llm benchmarking",
            "position": 14,
            "search_volume": 2400,
            "ctr": 0.031,
            "target_url": "/blog/local-llm-guide",
        },
        {
            "keyword": "compare local llms",
            "position": 8,
            "search_volume": 1800,
            "ctr": 0.048,
            "target_url": "/blog/local-llm-guide",
        },
        {
            "keyword": "ollama vs lm studio",
            "position": 5,
            "search_volume": 3200,
            "ctr": 0.062,
            "target_url": "/blog/local-llm-guide",
        },
        {
            "keyword": "local llm pricing",
            "position": 22,
            "search_volume": 900,
            "ctr": 0.018,
            "target_url": "/pricing",
        },
        {
            "keyword": "offline ai benchmarking tool",
            "position": 11,
            "search_volume": 1300,
            "ctr": 0.027,
            "target_url": "/",
        },
    )

    INTERNAL_LINKS: tuple[dict[str, str], ...] = (
        {
            "url": "/blog/local-llm-guide",
            "anchor": "local LLM benchmarking guide",
            "reason": "Highest-ranking page for local llm benchmarking terms.",
        },
        {
            "url": "/pricing",
            "anchor": "compare local LLM plans and limits",
            "reason": "Natural commercial next step for readers comparing tools.",
        },
        {
            "url": "/",
            "anchor": "live benchmark dashboard",
            "reason": "Gives readers a path to run their own comparison.",
        },
    )

    TRAFFIC: dict[str, dict[str, Any]] = {
        "last_30d": {
            "period": "last_30d",
            "sessions": 48200,
            "users": 36150,
            "bounce_rate": 0.412,
            "conversion_rate": 0.0284,
            "conversions": 1369,
        },
        "prev_30d": {
            "period": "prev_30d",
            "sessions": 47800,
            "users": 35800,
            "bounce_rate": 0.388,
            "conversion_rate": 0.0341,
            "conversions": 1630,
        },
    }

    LANDING_PAGES: dict[str, list[dict[str, Any]]] = {
        "last_30d": [
            {
                "path": "/",
                "device": "mobile",
                "sessions": 15200,
                "bounce_rate": 0.402,
                "avg_engagement_time_sec": 68,
                "conversions": 512,
            },
            {
                "path": "/",
                "device": "desktop",
                "sessions": 13200,
                "bounce_rate": 0.351,
                "avg_engagement_time_sec": 91,
                "conversions": 603,
            },
            {
                "path": "/pricing",
                "device": "mobile",
                "sessions": 18400,
                "bounce_rate": 0.527,
                "avg_engagement_time_sec": 42,
                "conversions": 214,
            },
            {
                "path": "/pricing",
                "device": "desktop",
                "sessions": 11400,
                "bounce_rate": 0.371,
                "avg_engagement_time_sec": 96,
                "conversions": 942,
            },
            {
                "path": "/blog/local-llm-guide",
                "device": "mobile",
                "sessions": 9100,
                "bounce_rate": 0.558,
                "avg_engagement_time_sec": 74,
                "conversions": 82,
            },
        ],
        "prev_30d": [
            {
                "path": "/",
                "device": "mobile",
                "sessions": 14900,
                "bounce_rate": 0.397,
                "avg_engagement_time_sec": 72,
                "conversions": 548,
            },
            {
                "path": "/",
                "device": "desktop",
                "sessions": 13000,
                "bounce_rate": 0.349,
                "avg_engagement_time_sec": 93,
                "conversions": 596,
            },
            {
                "path": "/pricing",
                "device": "mobile",
                "sessions": 17900,
                "bounce_rate": 0.401,
                "avg_engagement_time_sec": 71,
                "conversions": 388,
            },
            {
                "path": "/pricing",
                "device": "desktop",
                "sessions": 10900,
                "bounce_rate": 0.368,
                "avg_engagement_time_sec": 94,
                "conversions": 911,
            },
            {
                "path": "/blog/local-llm-guide",
                "device": "mobile",
                "sessions": 8700,
                "bounce_rate": 0.551,
                "avg_engagement_time_sec": 76,
                "conversions": 79,
            },
        ],
    }

    FUNNELS: dict[str, list[dict[str, Any]]] = {
        "mobile": [
            {"step": "landing", "users": 18400},
            {"step": "pricing", "users": 6120},
            {"step": "signup", "users": 1400},
            {"step": "checkout", "users": 214},
        ],
        "desktop": [
            {"step": "landing", "users": 29800},
            {"step": "pricing", "users": 13120},
            {"step": "signup", "users": 3420},
            {"step": "checkout", "users": 1152},
        ],
    }

    def __init__(self) -> None:
        super().__init__("site_analytics_mcp")
        self._pages = deepcopy(self.PAGES)
        self._register_seo_tools()
        self._register_analytics_tools()

    def page_state(self, url: str) -> dict[str, Any] | None:
        """Return a copy of the current in-memory page record for verification."""
        page = self._pages.get(url)
        return deepcopy(page) if page is not None else None

    def _register_seo_tools(self) -> None:
        self.register(
            ToolSpec(
                "seo_get_page_audit",
                "Audit one site page: title, meta description, headings, canonical, broken links, and word count.",
                _schema({"url": _string_property("Page path, for example /pricing")}, ["url"]),
            ),
            self._seo_get_page_audit,
        )
        self.register(
            ToolSpec(
                "seo_get_keyword_rankings",
                "Return the fixed keyword ranking table for a domain.",
                _schema({"domain": _string_property("Domain to inspect")}, ["domain"]),
            ),
            self._seo_get_keyword_rankings,
        )
        self.register(
            ToolSpec(
                "seo_check_core_web_vitals",
                "Return LCP, INP, and CLS with mobile and desktop scores for a page.",
                _schema({"url": _string_property("Page path")}, ["url"]),
            ),
            self._seo_check_core_web_vitals,
        )
        self.register(
            ToolSpec(
                "seo_get_internal_links",
                "Return approved internal link targets and anchor text for a topic.",
                _schema({"topic": _string_property("Target topic")}, ["topic"]),
            ),
            self._seo_get_internal_links,
        )
        self.register(
            ToolSpec(
                "seo_update_meta_tags",
                "Validate lengths and update the in-memory title and meta description of a page.",
                _schema(
                    {
                        "url": _string_property("Page path"),
                        "title": _string_property("New title, at most 60 characters"),
                        "meta_description": _string_property(
                            "New meta description, between 120 and 160 characters"
                        ),
                    },
                    ["url", "title", "meta_description"],
                ),
            ),
            self._seo_update_meta_tags,
        )

    def _register_analytics_tools(self) -> None:
        periods = {"enum": ["last_30d", "prev_30d"], "type": "string"}
        self.register(
            ToolSpec(
                "ga_get_traffic_overview",
                "Return sessions, users, bounce rate, and conversion rate for a period.",
                _schema({"period": periods}, ["period"]),
            ),
            self._ga_get_traffic_overview,
        )
        self.register(
            ToolSpec(
                "ga_get_landing_pages",
                "Return per-page sessions, bounce rate, engagement time, and conversions by device.",
                _schema({"period": periods}, ["period"]),
            ),
            self._ga_get_landing_pages,
        )
        self.register(
            ToolSpec(
                "ga_get_conversion_funnel",
                "Return landing -> pricing -> signup -> checkout drop-offs for a device.",
                _schema(
                    {"device": {"type": "string", "enum": ["mobile", "desktop"]}},
                    ["device"],
                ),
            ),
            self._ga_get_conversion_funnel,
        )
        self.register(
            ToolSpec(
                "ga_compare_periods",
                "Compare last_30d against prev_30d for one metric with exact percentage delta.",
                _schema(
                    {
                        "metric": {
                            "type": "string",
                            "enum": [
                                "sessions",
                                "users",
                                "bounce_rate",
                                "conversion_rate",
                                "conversions",
                            ],
                        }
                    },
                    ["metric"],
                ),
            ),
            self._ga_compare_periods,
        )

    def _seo_get_page_audit(self, arguments: dict[str, Any]) -> dict[str, Any]:
        url = str(arguments.get("url", "")).strip()
        page = self._pages.get(url)
        if page is None:
            return {
                "ok": False,
                "error": f"Unknown page '{url}'",
                "known_pages": sorted(self._pages),
            }
        issues: list[dict[str, str]] = []
        if page["h1_count"] != 1:
            issues.append(
                {
                    "severity": "high",
                    "issue": f"Found {page['h1_count']} H1 tags; use exactly one.",
                }
            )
        if page["h2_issues"]:
            issues.extend({"severity": "medium", "issue": text} for text in page["h2_issues"])
        if not page["canonical"]:
            issues.append({"severity": "medium", "issue": "Canonical tag is missing."})
        if page["broken_links"]:
            issues.append(
                {
                    "severity": "high",
                    "issue": f"Broken links: {', '.join(page['broken_links'])}",
                }
            )
        if not 120 <= len(page["meta_description"]) <= 160:
            issues.append(
                {
                    "severity": "medium",
                    "issue": (
                        f"Meta description is {len(page['meta_description'])} characters; "
                        "target 120-160."
                    ),
                }
            )
        return {"ok": True, **deepcopy(page), "issues": issues}

    def _seo_get_keyword_rankings(self, arguments: dict[str, Any]) -> dict[str, Any]:
        domain = str(arguments.get("domain", "")).strip() or "example.com"
        return {
            "ok": True,
            "domain": domain,
            "keywords": [dict(row) for row in self.KEYWORDS],
        }

    def _seo_check_core_web_vitals(self, arguments: dict[str, Any]) -> dict[str, Any]:
        url = str(arguments.get("url", "")).strip()
        if url not in self._pages:
            return {"ok": False, "error": f"Unknown page '{url}'"}
        if url == "/pricing":
            mobile = {"lcp_ms": 3200, "inp_ms": 260, "cls": 0.18, "score": 54}
            desktop = {"lcp_ms": 1400, "inp_ms": 90, "cls": 0.04, "score": 92}
        else:
            mobile = {"lcp_ms": 1900, "inp_ms": 120, "cls": 0.06, "score": 88}
            desktop = {"lcp_ms": 1200, "inp_ms": 70, "cls": 0.03, "score": 96}
        return {
            "ok": True,
            "url": url,
            "mobile": mobile,
            "desktop": desktop,
            "passes_core_web_vitals": {
                "mobile": mobile["lcp_ms"] <= 2500
                and mobile["inp_ms"] <= 200
                and mobile["cls"] <= 0.1,
                "desktop": desktop["lcp_ms"] <= 2500
                and desktop["inp_ms"] <= 200
                and desktop["cls"] <= 0.1,
            },
        }

    def _seo_get_internal_links(self, arguments: dict[str, Any]) -> dict[str, Any]:
        topic = str(arguments.get("topic", "")).strip()
        return {
            "ok": True,
            "topic": topic,
            "approved_links": [dict(link) for link in self.INTERNAL_LINKS],
            "guidance": (
                "Use the suggested anchors verbatim and link to at least two approved "
                "targets from the article body."
            ),
        }

    def _seo_update_meta_tags(self, arguments: dict[str, Any]) -> dict[str, Any]:
        url = str(arguments.get("url", "")).strip()
        title = str(arguments.get("title", "")).strip()
        description = str(arguments.get("meta_description", "")).strip()
        page = self._pages.get(url)
        errors: list[str] = []
        if page is None:
            errors.append(f"Unknown page '{url}'. Known pages: {sorted(self._pages)}")
        if not title:
            errors.append("Title must not be empty.")
        elif len(title) > 60:
            errors.append(f"Title is {len(title)} characters; maximum is 60.")
        if not description:
            errors.append("Meta description must not be empty.")
        elif not 120 <= len(description) <= 160:
            errors.append(
                f"Meta description is {len(description)} characters; "
                "allowed range is 120-160."
            )
        if errors:
            return {
                "ok": False,
                "status": "rejected",
                "url": url,
                "errors": errors,
                "constraints": {"title_max": 60, "meta_description_min": 120, "meta_description_max": 160},
            }
        previous = {
            "title": page["title"],
            "meta_description": page["meta_description"],
        }
        page["title"] = title
        page["meta_description"] = description
        return {
            "ok": True,
            "status": "updated",
            "url": url,
            "title": title,
            "meta_description": description,
            "title_length": len(title),
            "meta_description_length": len(description),
            "previous": previous,
        }

    def _period(self, value: Any) -> str:
        period = str(value)
        return period if period in self.TRAFFIC else "last_30d"

    def _traffic(self, period: str) -> dict[str, Any]:
        return dict(self.TRAFFIC[self._period(period)])

    def _ga_get_traffic_overview(self, arguments: dict[str, Any]) -> dict[str, Any]:
        period = self._period(arguments.get("period"))
        overview = self._traffic(period)
        other = "prev_30d" if period == "last_30d" else "last_30d"
        overview["deltas_vs_" + other] = {
            metric: _pct_delta(overview[metric], self.TRAFFIC[other][metric])
            for metric in ("sessions", "users", "bounce_rate", "conversion_rate")
        }
        return {"ok": True, **overview}

    def _ga_get_landing_pages(self, arguments: dict[str, Any]) -> dict[str, Any]:
        period = self._period(arguments.get("period"))
        pages = [dict(page) for page in self.LANDING_PAGES[period]]
        payload: dict[str, Any] = {"ok": True, "period": period, "pages": pages}
        if period == "last_30d":
            current = next(
                page
                for page in pages
                if page["path"] == "/pricing" and page["device"] == "mobile"
            )
            previous = next(
                page
                for page in self.LANDING_PAGES["prev_30d"]
                if page["path"] == "/pricing" and page["device"] == "mobile"
            )
            payload["regression_notes"] = [
                (
                    "Mobile /pricing conversions fell from "
                    f"{previous['conversions']} to {current['conversions']} "
                    f"({_pct_delta(current['conversions'], previous['conversions'])}%)."
                ),
                (
                    "Mobile /pricing bounce rate rose from "
                    f"{previous['bounce_rate']} to {current['bounce_rate']}."
                ),
                (
                    "Mobile /pricing average engagement fell from "
                    f"{previous['avg_engagement_time_sec']}s to "
                    f"{current['avg_engagement_time_sec']}s."
                ),
            ]
        return payload

    def _ga_get_conversion_funnel(self, arguments: dict[str, Any]) -> dict[str, Any]:
        device = str(arguments.get("device", "mobile")).lower()
        if device not in self.FUNNELS:
            return {
                "ok": False,
                "error": f"Unknown device '{device}'",
                "known_devices": sorted(self.FUNNELS),
            }
        steps: list[dict[str, Any]] = []
        previous_users: int | None = None
        for raw in self.FUNNELS[device]:
            users = raw["users"]
            steps.append(
                {
                    "step": raw["step"],
                    "users": users,
                    "drop_off_from_previous_pct": (
                        round((previous_users - users) / previous_users * 100.0, 2)
                        if previous_users
                        else None
                    ),
                }
            )
            previous_users = users
        largest = max(
            (step for step in steps if step["drop_off_from_previous_pct"] is not None),
            key=lambda step: step["drop_off_from_previous_pct"],
        )
        return {
            "ok": True,
            "device": device,
            "steps": steps,
            "largest_drop_off": {
                "step": largest["step"],
                "drop_off_pct": largest["drop_off_from_previous_pct"],
            },
        }

    def _ga_compare_periods(self, arguments: dict[str, Any]) -> dict[str, Any]:
        metric = str(arguments.get("metric", "sessions"))
        if metric not in self.TRAFFIC["last_30d"] or metric == "period":
            return {
                "ok": False,
                "error": f"Unknown metric '{metric}'",
                "known_metrics": [
                    key for key in self.TRAFFIC["last_30d"] if key != "period"
                ],
            }
        current = self.TRAFFIC["last_30d"][metric]
        previous = self.TRAFFIC["prev_30d"][metric]
        delta_pct = _pct_delta(current, previous)
        return {
            "ok": True,
            "metric": metric,
            "prev_30d": previous,
            "last_30d": current,
            "absolute_delta": round(current - previous, 6),
            "delta_pct": delta_pct,
            "direction": "up" if delta_pct > 0 else "down" if delta_pct < 0 else "flat",
        }


_BLENDER_MESH_TYPES = ("cube", "uv_sphere", "cylinder", "torus", "plane")
_BLENDER_ANIMATION_PROPERTIES = ("location", "rotation_euler", "scale")


class BlenderMcpEnv(ToolEnvironment):
    """Zero-install Blender MCP sandbox with deterministic, inspectable scene state."""

    INITIAL_STATE: dict[str, Any] = {
        "scene_name": "ProductStage",
        "render_engine": "CYCLES",
        "resolution": [1920, 1080],
        "frame_range": [1, 120],
        "active_camera": "Camera",
        "camera_location": [4.0, -4.0, 3.0],
        "camera_target": "Cube",
        "key_light_energy": 250.0,
        "light_color_temp": 5600,
        "objects": {
            "Cube": {
                "type": "cube",
                "location": [0.0, 0.0, 0.0],
                "scale": [1.0, 1.0, 1.0],
                "material": None,
                "keyframes": [],
            }
        },
        "materials": {},
        "renders": [],
    }

    def __init__(self) -> None:
        super().__init__("blender_mcp")
        self.state = deepcopy(self.INITIAL_STATE)
        self._register_tools()

    def scene_state(self) -> dict[str, Any]:
        """Return a detached copy of the live scene state for verification."""
        return deepcopy(self.state)

    def _register_tools(self) -> None:
        value_schema = {
            "anyOf": [_number_property("Scalar value"), _vector_property("Vector value")],
        }
        specs: list[tuple[ToolSpec, Handler]] = [
            (
                ToolSpec(
                    "blender_get_scene_info",
                    "Inspect the active Blender scene: settings, objects, materials, and renders.",
                    _schema({}, []),
                ),
                self._blender_get_scene_info,
            ),
            (
                ToolSpec(
                    "blender_create_object",
                    "Create or update a mesh object with a location and scale in the active scene.",
                    _schema(
                        {
                            "name": _string_property("Unique object name"),
                            "mesh_type": {
                                "type": "string",
                                "enum": list(_BLENDER_MESH_TYPES),
                            },
                            "location": _vector_property("World-space location [x, y, z]"),
                            "scale": _vector_property("Object scale [x, y, z]"),
                        },
                        ["name", "mesh_type"],
                    ),
                ),
                self._blender_create_object,
            ),
            (
                ToolSpec(
                    "blender_set_material",
                    "Create and bind a PBR material with a hex color, metallic, and roughness.",
                    _schema(
                        {
                            "object_name": _string_property("Existing object name"),
                            "color_hex": _string_property("Base color as #RRGGBB or #RGB"),
                            "metallic": _number_property(
                                "Metallic factor from 0 to 1", minimum=0.0, maximum=1.0
                            ),
                            "roughness": _number_property(
                                "Roughness factor from 0 to 1", minimum=0.0, maximum=1.0
                            ),
                        },
                        ["object_name", "color_hex", "metallic", "roughness"],
                    ),
                ),
                self._blender_set_material,
            ),
            (
                ToolSpec(
                    "blender_set_camera_and_light",
                    "Aim the camera at an existing object and configure the key light.",
                    _schema(
                        {
                            "camera_location": _vector_property(
                                "Camera world-space location [x, y, z]"
                            ),
                            "look_at_object": _string_property("Existing object to target"),
                            "key_light_energy": _number_property(
                                "Key light energy in watts", minimum=0.0
                            ),
                            "light_color_temp": _number_property(
                                "Key light color temperature in Kelvin", minimum=1.0
                            ),
                        },
                        ["camera_location", "look_at_object", "key_light_energy"],
                    ),
                ),
                self._blender_set_camera_and_light,
            ),
            (
                ToolSpec(
                    "blender_animate_keyframe",
                    "Record one start-to-end keyframe clip on an object property.",
                    _schema(
                        {
                            "object_name": _string_property("Existing object name"),
                            "property": {
                                "type": "string",
                                "enum": list(_BLENDER_ANIMATION_PROPERTIES),
                            },
                            "start_frame": _number_property("Start frame"),
                            "end_frame": _number_property("End frame, greater than start frame"),
                            "start_value": {**value_schema, "description": "Value at start frame"},
                            "end_value": {**value_schema, "description": "Value at end frame"},
                        },
                        [
                            "object_name",
                            "property",
                            "start_frame",
                            "end_frame",
                            "start_value",
                            "end_value",
                        ],
                    ),
                ),
                self._blender_animate_keyframe,
            ),
            (
                ToolSpec(
                    "blender_render_preview",
                    "Render a deterministic preview once the scene has an object beyond the default Cube.",
                    _schema(
                        {
                            "samples": {
                                "type": "integer",
                                "minimum": 1,
                                "description": "Cycles sample count",
                            },
                            "output_path": _string_property("Preview image path"),
                        },
                        [],
                    ),
                ),
                self._blender_render_preview,
            ),
        ]
        for spec, handler in specs:
            self.register(spec, handler)

    def _missing_object(self, name: str) -> dict[str, Any]:
        return {
            "ok": False,
            "error": f"Object '{name}' does not exist in the active scene.",
            "available_objects": sorted(self.state["objects"]),
        }

    def _blender_get_scene_info(self, _arguments: dict[str, Any]) -> dict[str, Any]:
        state = self.scene_state()
        return {
            "ok": True,
            **state,
            "object_count": len(state["objects"]),
            "material_count": len(state["materials"]),
            "render_count": len(state["renders"]),
        }

    def _blender_create_object(self, arguments: dict[str, Any]) -> dict[str, Any]:
        name = str(arguments.get("name", "")).strip()
        mesh_type = str(arguments.get("mesh_type", "")).strip().lower()
        if not name:
            return {"ok": False, "error": "Object name must not be empty."}
        if mesh_type not in _BLENDER_MESH_TYPES:
            return {
                "ok": False,
                "error": f"Unsupported mesh type '{mesh_type}'.",
                "supported_mesh_types": list(_BLENDER_MESH_TYPES),
            }
        location = _vector3(arguments.get("location", [0.0, 0.0, 0.0]))
        scale = _vector3(arguments.get("scale", [1.0, 1.0, 1.0]))
        if location is None or scale is None:
            return {
                "ok": False,
                "error": "location and scale must be arrays of exactly three numbers.",
            }
        previous = self.state["objects"].get(name, {})
        created = not previous
        self.state["objects"][name] = {
            "type": mesh_type,
            "location": location,
            "scale": scale,
            "material": previous.get("material"),
            "keyframes": list(previous.get("keyframes") or []),
        }
        return {
            "ok": True,
            "status": "created" if created else "updated",
            "name": name,
            "mesh_type": mesh_type,
            "location": location,
            "scale": scale,
            "object_count": len(self.state["objects"]),
        }

    def _blender_set_material(self, arguments: dict[str, Any]) -> dict[str, Any]:
        name = str(arguments.get("object_name", "")).strip()
        if name not in self.state["objects"]:
            return self._missing_object(name)
        color = _color_hex(arguments.get("color_hex"))
        metallic = _unit_number(arguments.get("metallic"))
        roughness = _unit_number(arguments.get("roughness"))
        errors: list[str] = []
        if color is None:
            errors.append("color_hex must be a hex color such as #4A90E2.")
        if metallic is None:
            errors.append("metallic must be a number from 0 to 1.")
        if roughness is None:
            errors.append("roughness must be a number from 0 to 1.")
        if errors:
            return {"ok": False, "error": " ".join(errors)}
        material_name = f"{name}_material"
        material = {
            "object_name": name,
            "color_hex": color,
            "metallic": metallic,
            "roughness": roughness,
        }
        self.state["materials"][material_name] = material
        self.state["objects"][name]["material"] = material_name
        return {
            "ok": True,
            "status": "bound",
            "material_name": material_name,
            **material,
        }

    def _blender_set_camera_and_light(self, arguments: dict[str, Any]) -> dict[str, Any]:
        location = _vector3(arguments.get("camera_location"))
        if location is None:
            return {
                "ok": False,
                "error": "camera_location must be an array of exactly three numbers.",
            }
        target = str(arguments.get("look_at_object", "")).strip()
        if target not in self.state["objects"]:
            return self._missing_object(target)
        energy = _finite_number(arguments.get("key_light_energy"))
        if energy is None or energy < 0.0:
            return {"ok": False, "error": "key_light_energy must be a non-negative number."}
        temperature = _finite_number(arguments.get("light_color_temp", 5600))
        if temperature is None or temperature <= 0.0:
            return {"ok": False, "error": "light_color_temp must be a positive number."}
        self.state["camera_location"] = location
        self.state["camera_target"] = target
        self.state["active_camera"] = "Camera"
        self.state["key_light_energy"] = energy
        self.state["light_color_temp"] = int(temperature)
        return {
            "ok": True,
            "status": "configured",
            "active_camera": self.state["active_camera"],
            "camera_location": location,
            "camera_target": target,
            "key_light_energy": energy,
            "light_color_temp": self.state["light_color_temp"],
        }

    def _blender_animate_keyframe(self, arguments: dict[str, Any]) -> dict[str, Any]:
        name = str(arguments.get("object_name", "")).strip()
        if name not in self.state["objects"]:
            return self._missing_object(name)
        prop = str(arguments.get("property", "")).strip().lower()
        if prop not in _BLENDER_ANIMATION_PROPERTIES:
            return {
                "ok": False,
                "error": f"Unsupported animation property '{prop}'.",
                "supported_properties": list(_BLENDER_ANIMATION_PROPERTIES),
            }
        start = _finite_number(arguments.get("start_frame"))
        end = _finite_number(arguments.get("end_frame"))
        if start is None or end is None:
            return {"ok": False, "error": "start_frame and end_frame must be numbers."}
        if end <= start:
            return {
                "ok": False,
                "error": "end_frame must be greater than start_frame.",
                "start_frame": start,
                "end_frame": end,
            }
        start_value = _animation_value(arguments.get("start_value"))
        end_value = _animation_value(arguments.get("end_value"))
        if start_value is None or end_value is None:
            return {
                "ok": False,
                "error": "start_value and end_value must be numbers or vectors of three numbers.",
            }
        clip = {
            "property": prop,
            "start_frame": int(start),
            "end_frame": int(end),
            "start_value": start_value,
            "end_value": end_value,
        }
        self.state["objects"][name]["keyframes"].append(clip)
        return {
            "ok": True,
            "status": "keyframed",
            "object_name": name,
            **clip,
            "keyframe_count": len(self.state["objects"][name]["keyframes"]),
        }

    def _blender_render_preview(self, arguments: dict[str, Any]) -> dict[str, Any]:
        if len(self.state["objects"]) < 2:
            return {
                "ok": False,
                "error": (
                    "Nothing new to render: create at least one object beyond 'Cube' "
                    "before calling blender_render_preview."
                ),
                "object_count": len(self.state["objects"]),
            }
        samples = arguments.get("samples", 32)
        if isinstance(samples, bool) or not isinstance(samples, int) or samples <= 0:
            return {"ok": False, "error": "samples must be a positive integer."}
        output_path = str(arguments.get("output_path") or "").strip()
        if not output_path:
            output_path = "./renders/productstage_preview.png"
        record = {
            "scene_name": self.state["scene_name"],
            "status": "rendered",
            "engine": self.state["render_engine"],
            "samples": samples,
            "output_path": output_path,
            "render_time_sec": 1.42,
            "resolution": list(self.state["resolution"]),
            "frame": int(self.state["frame_range"][0]),
            "objects": sorted(self.state["objects"]),
        }
        self.state["renders"].append(record)
        return {"ok": True, **record, "render_count": len(self.state["renders"])}


class MultiToolEnv(ToolEnvironment):
    """Enterprise ecosystem with ten tools, including recoverable SQL errors."""

    VALID_TABLES = ("accounts", "subscriptions", "events")
    TABLE_COLUMNS = {
        "accounts": ["id", "company", "plan", "health_score", "mrr_usd"],
        "subscriptions": ["id", "account_id", "status", "renewal_date", "seats"],
        "events": ["id", "account_id", "name", "occurred_at"],
    }

    def __init__(self) -> None:
        super().__init__("multi_tool_enterprise")
        self.analytics = SiteAnalyticsMcpEnv()
        self.state: dict[str, list[dict[str, Any]]] = {
            "cms_posts": [],
            "emails": [],
            "calendar_events": [],
            "slack_alerts": [],
            "webhooks": [],
        }
        self._register_tools()

    def _register_tools(self) -> None:
        specs: list[tuple[ToolSpec, Handler]] = [
            (
                ToolSpec(
                    "crm_lookup_customer",
                    "Look up an enterprise customer account by identifier.",
                    _schema({"customer_id": _string_property("Customer identifier")}, ["customer_id"]),
                ),
                self._crm_lookup_customer,
            ),
            (
                ToolSpec(
                    "billing_check_invoice",
                    "Check the payment status of an invoice.",
                    _schema({"invoice_id": _string_property("Invoice identifier")}, ["invoice_id"]),
                ),
                self._billing_check_invoice,
            ),
            (
                ToolSpec(
                    "ga_query_funnel",
                    "Query the landing -> pricing -> signup -> checkout funnel.",
                    _schema(
                        {"device": {"type": "string", "enum": ["mobile", "desktop"]}},
                        ["device"],
                    ),
                ),
                self._ga_query_funnel,
            ),
            (
                ToolSpec(
                    "seo_audit_page",
                    "Audit an SEO page in the website sandbox.",
                    _schema({"url": _string_property("Page path")}, ["url"]),
                ),
                self._seo_audit_page,
            ),
            (
                ToolSpec(
                    "cms_publish_post",
                    "Publish a post to the in-memory CMS.",
                    _schema(
                        {
                            "title": _string_property("Post title"),
                            "content": _string_property("Post body"),
                            "slug": _string_property("URL slug"),
                        },
                        ["title", "content", "slug"],
                    ),
                ),
                self._cms_publish_post,
            ),
            (
                ToolSpec(
                    "email_send_campaign",
                    "Queue an email for a customer.",
                    _schema(
                        {
                            "recipient": _string_property("Recipient email"),
                            "subject": _string_property("Subject line"),
                            "body": _string_property("Email body"),
                        },
                        ["recipient", "subject", "body"],
                    ),
                ),
                self._email_send_campaign,
            ),
            (
                ToolSpec(
                    "calendar_schedule_review",
                    "Schedule an account review event.",
                    _schema(
                        {
                            "title": _string_property("Event title"),
                            "datetime": _string_property("ISO datetime"),
                            "attendees": {
                                "type": "array",
                                "items": {"type": "string"},
                                "description": "Attendee emails",
                            },
                        },
                        ["title", "datetime", "attendees"],
                    ),
                ),
                self._calendar_schedule_review,
            ),
            (
                ToolSpec(
                    "slack_post_alert",
                    "Post a churn alert to a Slack channel.",
                    _schema(
                        {
                            "channel": _string_property("Channel name"),
                            "message": _string_property("Alert text"),
                        },
                        ["channel", "message"],
                    ),
                ),
                self._slack_post_alert,
            ),
            (
                ToolSpec(
                    "db_run_readonly_query",
                    "Run a read-only SQL SELECT against accounts, subscriptions, or events.",
                    _schema({"query": _string_property("Read-only SELECT statement")}, ["query"]),
                ),
                self._db_run_readonly_query,
            ),
            (
                ToolSpec(
                    "webhook_dispatch",
                    "Dispatch a JSON webhook to a configured endpoint.",
                    _schema(
                        {
                            "url": _string_property("HTTPS webhook URL"),
                            "payload": {
                                "type": "object",
                                "description": "JSON payload to deliver",
                            },
                        },
                        ["url", "payload"],
                    ),
                ),
                self._webhook_dispatch,
            ),
        ]
        for spec, handler in specs:
            self.register(spec, handler)

    def _crm_lookup_customer(self, arguments: dict[str, Any]) -> dict[str, Any]:
        customer_id = str(arguments.get("customer_id", "")).strip()
        if customer_id.upper() != "ACC-1042":
            return {
                "ok": False,
                "error": f"Customer '{customer_id}' not found.",
                "known_ids": ["ACC-1042"],
            }
        return {
            "ok": True,
            "customer_id": customer_id,
            "company": "Northwind Labs",
            "status": "at_risk",
            "mrr_usd": 14900,
            "seats": 42,
            "health_score": 41,
            "renewal_date": "2026-12-28",
            "owner": "success-team@example.com",
            "risk_signals": ["three failed payments", "seat count down 18%", "checkout drop on mobile"],
        }

    def _billing_check_invoice(self, arguments: dict[str, Any]) -> dict[str, Any]:
        invoice_id = str(arguments.get("invoice_id", "")).strip() or "INV-8821"
        return {
            "ok": True,
            "invoice_id": invoice_id,
            "status": "overdue",
            "amount_due_usd": 14900,
            "days_overdue": 18,
            "last_attempt": "2026-11-24T09:12:00Z",
            "payment_method": "card_ending_4242",
        }

    def _ga_query_funnel(self, arguments: dict[str, Any]) -> dict[str, Any]:
        return self.analytics._ga_get_conversion_funnel(arguments)

    def _seo_audit_page(self, arguments: dict[str, Any]) -> dict[str, Any]:
        return self.analytics._seo_get_page_audit(arguments)

    def _cms_publish_post(self, arguments: dict[str, Any]) -> dict[str, Any]:
        post = {
            "id": f"post-{len(self.state['cms_posts']) + 1:03d}",
            "title": str(arguments.get("title", "")),
            "slug": str(arguments.get("slug", "")),
            "content": str(arguments.get("content", "")),
            "status": "published",
        }
        self.state["cms_posts"].append(post)
        return {"ok": True, **post}

    def _email_send_campaign(self, arguments: dict[str, Any]) -> dict[str, Any]:
        email = {
            "id": f"msg-{len(self.state['emails']) + 1:03d}",
            "recipient": str(arguments.get("recipient", "")),
            "subject": str(arguments.get("subject", "")),
            "body": str(arguments.get("body", "")),
            "status": "queued",
        }
        self.state["emails"].append(email)
        return {"ok": True, **email}

    def _calendar_schedule_review(self, arguments: dict[str, Any]) -> dict[str, Any]:
        event = {
            "id": f"evt-{len(self.state['calendar_events']) + 1:03d}",
            "title": str(arguments.get("title", "")),
            "datetime": str(arguments.get("datetime", "")),
            "attendees": list(arguments.get("attendees") or []),
            "status": "scheduled",
        }
        self.state["calendar_events"].append(event)
        return {"ok": True, **event}

    def _slack_post_alert(self, arguments: dict[str, Any]) -> dict[str, Any]:
        alert = {
            "ts": f"1710000.{len(self.state['slack_alerts']) + 1:04d}",
            "channel": str(arguments.get("channel", "")),
            "message": str(arguments.get("message", "")),
            "status": "posted",
        }
        self.state["slack_alerts"].append(alert)
        return {"ok": True, **alert}

    def _db_run_readonly_query(self, arguments: dict[str, Any]) -> dict[str, Any]:
        query = str(arguments.get("query", "")).strip()
        if not query.lower().startswith("select"):
            return {
                "ok": False,
                "error": "Only read-only SELECT statements are allowed.",
                "schema_hint": {"valid_tables": list(self.VALID_TABLES)},
            }
        match = re.search(r"\bfrom\s+([a-zA-Z_][a-zA-Z0-9_]*)", query, re.IGNORECASE)
        table = match.group(1).lower() if match else ""
        if table not in self.VALID_TABLES:
            return {
                "ok": False,
                "error": (
                    f"Relation '{table or 'unknown'}' does not exist in the read-only "
                    "analytics replica."
                ),
                "schema_hint": {
                    "valid_tables": list(self.VALID_TABLES),
                    "columns": self.TABLE_COLUMNS,
                    "suggestion": "Retry with SELECT ... FROM accounts or subscriptions.",
                },
            }
        rows = {
            "accounts": [
                {
                    "id": "ACC-1042",
                    "company": "Northwind Labs",
                    "plan": "enterprise",
                    "health_score": 41,
                    "mrr_usd": 14900,
                }
            ],
            "subscriptions": [
                {
                    "id": "SUB-3301",
                    "account_id": "ACC-1042",
                    "status": "past_due",
                    "renewal_date": "2026-12-28",
                    "seats": 42,
                }
            ],
            "events": [
                {
                    "id": "EVT-9012",
                    "account_id": "ACC-1042",
                    "name": "checkout_failed",
                    "occurred_at": "2026-11-24T09:00:00Z",
                }
            ],
        }
        return {
            "ok": True,
            "table": table,
            "columns": self.TABLE_COLUMNS[table],
            "rows": rows[table],
            "row_count": len(rows[table]),
        }

    def _webhook_dispatch(self, arguments: dict[str, Any]) -> dict[str, Any]:
        url = str(arguments.get("url", ""))
        if not url.startswith("https://"):
            return {
                "ok": False,
                "error": "Webhook URL must use HTTPS.",
                "example": "https://hooks.example.com/alerts",
            }
        delivery = {
            "id": f"del-{len(self.state['webhooks']) + 1:03d}",
            "url": url,
            "payload": dict(arguments.get("payload") or {}),
            "status": "accepted",
        }
        self.state["webhooks"].append(delivery)
        return {"ok": True, **delivery}


def build_environment(name: str) -> ToolEnvironment:
    """Create a fresh tool environment by its benchmark identifier."""
    if name == "site_analytics":
        return SiteAnalyticsMcpEnv()
    if name == "multi_tool":
        return MultiToolEnv()
    elif name == "blender_mcp":
        return BlenderMcpEnv()
    raise ValueError(f"Unknown tool environment: {name}")
