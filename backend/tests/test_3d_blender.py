"""Tests for the Three.js + GSAP and zero-install Blender MCP benchmark batch."""

from __future__ import annotations

import asyncio
import csv
import io
import json
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app import main as app_main
from app.api import routes
from app.benchmarks import advisor, evaluator, exporter
from app.benchmarks import runner as runner_module
from app.benchmarks.mcp_tools import BlenderMcpEnv, build_environment
from app.benchmarks.runner import BenchmarkRunner
from app.benchmarks.suites import all_tasks, get_task, select_tasks
from app.db import Database
from app.schemas import DiscoveredModel, LifecycleStatus
from app.services.inference import InferenceResult

CARD_CODE = """```tsx
import { useEffect, useRef } from "react";
import * as THREE from "three";
import gsap from "gsap";

export function ProductCard() {
  const host = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(45, 1, 0.1, 100);
    camera.position.z = 5;
    const renderer = new THREE.WebGLRenderer({ antialias: true });
    renderer.setSize(640, 360);
    host.current?.appendChild(renderer.domElement);

    const geometry = new THREE.TorusGeometry(1, 0.35, 24, 64);
    const material = new THREE.MeshStandardMaterial({ color: 0x4a90e2 });
    const mesh = new THREE.Mesh(geometry, material);
    scene.add(mesh);
    const light = new THREE.DirectionalLight(0xffffff, 1.2);
    light.position.set(3, 4, 5);
    scene.add(light);

    const timeline = gsap.timeline({ repeat: -1, yoyo: true });
    timeline.to(mesh.rotation, { y: 6.28, duration: 2.4, ease: "power2.inOut" });
    gsap.to(mesh.position, { y: 0.35, duration: 1.2, ease: "sine.inOut" });

    const onResize = () => {
      camera.aspect = window.innerWidth / window.innerHeight;
      camera.updateProjectionMatrix();
      renderer.setSize(window.innerWidth, window.innerHeight);
    };
    window.addEventListener("resize", onResize);
    let frame = 0;
    const render = () => {
      frame = requestAnimationFrame(render);
      renderer.render(scene, camera);
    };
    render();

    return () => {
      cancelAnimationFrame(frame);
      window.removeEventListener("resize", onResize);
      geometry.dispose();
      material.dispose();
      renderer.dispose();
    };
  }, []);
  return <div ref={host} aria-label="3D showcase card" />;
}
```"""

STAGE_CODE = """```tsx
import { useEffect, useRef } from "react";
import * as THREE from "three";
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls";
import gsap from "gsap";

export function ProductStage() {
  const host = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(50, 1, 0.1, 100);
    camera.position.set(0, 2, 7);
    const renderer = new THREE.WebGLRenderer({ antialias: true });
    host.current?.appendChild(renderer.domElement);
    const controls = new OrbitControls(camera, renderer.domElement);
    const ambient = new THREE.AmbientLight(0xffffff, 0.6);
    scene.add(ambient);

    const group = new THREE.Group();
    const shapes = [
      new THREE.BoxGeometry(1, 1, 1),
      new THREE.SphereGeometry(0.7, 24, 24),
      new THREE.TorusGeometry(0.6, 0.2, 16, 48),
      new THREE.CylinderGeometry(0.4, 0.4, 1.2, 24),
    ];
    const meshes = shapes.map((geometry, index) => {
      const material = new THREE.MeshStandardMaterial({ color: 0x4a90e2 });
      const mesh = new THREE.Mesh(geometry, material);
      mesh.position.x = index * 1.6 - 2.4;
      group.add(mesh);
      return mesh;
    });
    scene.add(group);

    const raycaster = new THREE.Raycaster();
    const pointer = new THREE.Vector2();
    const onPointerMove = (event: PointerEvent) => {
      pointer.x = (event.clientX / window.innerWidth) * 2 - 1;
      pointer.y = -(event.clientY / window.innerHeight) * 2 + 1;
      raycaster.setFromCamera(pointer, camera);
      const hits = raycaster.intersectObjects(meshes);
      for (const mesh of meshes) {
        (mesh.material as THREE.MeshStandardMaterial).emissive.setHex(0x000000);
      }
      if (hits.length) {
        const picked = hits[0].object as THREE.Mesh;
        (picked.material as THREE.MeshStandardMaterial).emissive.setHex(0x224466);
      }
    };
    window.addEventListener("pointermove", onPointerMove);

    const timeline = gsap.timeline({ repeat: -1, yoyo: true });
    timeline.to(camera.position, { z: 5, duration: 2.5, ease: "power2.inOut" }, 0);
    timeline.to(group.rotation, { y: 3.14, duration: 3.0, ease: "sine.inOut" }, 0);
    timeline.to(meshes[0].position, { y: 0.8, duration: 1.5, ease: "power1.out" }, 0.4);
    gsap.to(meshes[1].rotation, { z: 3.14, duration: 2.0, ease: "none" });

    const onResize = () => {
      camera.aspect = window.innerWidth / window.innerHeight;
      camera.updateProjectionMatrix();
      renderer.setSize(window.innerWidth, window.innerHeight);
    };
    window.addEventListener("resize", onResize);
    let frame = 0;
    const render = () => {
      frame = requestAnimationFrame(render);
      controls.update();
      renderer.render(scene, camera);
    };
    render();

    return () => {
      cancelAnimationFrame(frame);
      window.removeEventListener("pointermove", onPointerMove);
      window.removeEventListener("resize", onResize);
      timeline.kill();
      gsap.killTweensOf(meshes);
      for (const mesh of meshes) {
        mesh.geometry.dispose();
        (mesh.material as THREE.Material).dispose();
      }
      renderer.dispose();
    };
  }, []);
  return <div ref={host} aria-label="Interactive product stage" />;
}
```"""

BLENDER_SUMMARY = (
    "Scene ProductStage uses CYCLES at 1920 by 1080 over frames 1 to 120. "
    "I created a plane Backdrop and a torus Hero. The Hero material #4a90e2 has "
    "metallic 0.35 and roughness 0.25. The camera sits at [4.0, -4.0, 3.0] and "
    "targets Hero with key light energy 750.0 and color temperature 5600. A keyframe "
    "clip runs rotation_euler from frame 1 to frame 120. The rendered preview shows "
    "status rendered, engine CYCLES, samples 64.0, output path ./renders/hero.png, "
    "and render time 1.42 seconds."
)


def _model(model_id: str, *, capabilities: list[str] | None = None) -> DiscoveredModel:
    provider, key = model_id.split(":", 1)
    return DiscoveredModel(
        id=model_id,
        provider=provider,  # type: ignore[arg-type]
        model_key=key,
        display_name=key,
        model_type="llm",
        capabilities=capabilities or [],
    )


def _trace_call(
    tool: str, arguments: dict[str, Any], result: dict[str, Any]
) -> dict[str, Any]:
    return {"turn": 0, "tool": tool, "arguments": arguments, "result": result}


async def _record(
    env: BlenderMcpEnv,
    trace: list[dict[str, Any]],
    tool: str,
    arguments: dict[str, Any],
) -> dict[str, Any]:
    result = await env.execute(tool, arguments)
    trace.append(_trace_call(tool, arguments, result))
    return result


async def _completed_blender_scene() -> tuple[BlenderMcpEnv, list[dict[str, Any]]]:
    env = BlenderMcpEnv()
    trace: list[dict[str, Any]] = []
    await _record(env, trace, "blender_get_scene_info", {})
    await _record(
        env,
        trace,
        "blender_create_object",
        {"name": "Backdrop", "mesh_type": "plane", "location": [0, 0, -0.5], "scale": [6, 6, 1]},
    )
    await _record(
        env,
        trace,
        "blender_create_object",
        {"name": "Hero", "mesh_type": "torus", "location": [0, 0, 1], "scale": [1.2, 1.2, 1.2]},
    )
    await _record(
        env,
        trace,
        "blender_set_material",
        {"object_name": "Hero", "color_hex": "#4A90E2", "metallic": 0.35, "roughness": 0.25},
    )
    await _record(
        env,
        trace,
        "blender_set_camera_and_light",
        {
            "camera_location": [4.0, -4.0, 3.0],
            "look_at_object": "Hero",
            "key_light_energy": 750.0,
            "light_color_temp": 5600,
        },
    )
    await _record(
        env,
        trace,
        "blender_animate_keyframe",
        {
            "object_name": "Hero",
            "property": "rotation_euler",
            "start_frame": 1,
            "end_frame": 120,
            "start_value": 0.0,
            "end_value": 6.283185,
        },
    )
    await _record(
        env,
        trace,
        "blender_render_preview",
        {"samples": 64, "output_path": "./renders/hero.png"},
    )
    return env, trace


async def _wait_for_run(runner: BenchmarkRunner, run_id: str) -> dict[str, Any]:
    for _ in range(500):
        row = await runner.get_run(run_id)
        if row is not None and row["status"] != "running":
            return row
        await asyncio.sleep(0.01)
    raise AssertionError("Run did not finish in time")


class _RecordingLifecycle:
    async def load_model(self, provider: str, model_key: str) -> float:
        return 5.0

    async def unload_all(self) -> None:
        return None

    async def get_loaded_models(self) -> LifecycleStatus:
        return LifecycleStatus(clean=True)


class _CodeInference:
    def __init__(self, text: str) -> None:
        self.text = text

    async def stream(
        self,
        model: DiscoveredModel,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        **_kwargs: Any,
    ) -> InferenceResult:
        return InferenceResult(
            text=self.text,
            tool_calls=[],
            ttft_ms=10.0,
            duration_ms=100.0,
            prompt_tokens=10,
            completion_tokens=20,
            total_tokens=30,
            tokens_per_sec=200.0,
        )


class _FakeSampler:
    def __init__(self, **_kwargs: Any) -> None:
        return None

    def start(self) -> None:
        return None

    async def stop(self) -> list[Any]:
        return []

    def summary(self) -> dict[str, float]:
        return {
            "peak_vram_mb": 4200.0,
            "peak_ram_mb": 6100.0,
            "avg_cpu_percent": 30.0,
            "avg_gpu_util_percent": 75.0,
        }


def _result_row(
    *, model_id: str, task_id: str, category: str, score: float, passed: bool = True
) -> dict[str, Any]:
    return {
        "run_id": "run-3d",
        "model_id": model_id,
        "provider": model_id.split(":", 1)[0],
        "model_key": model_id.split(":", 1)[1],
        "suite_id": "scene_3d_blender",
        "task_id": task_id,
        "task_title": task_id,
        "category": category,
        "status": "completed",
        "score": score,
        "max_score": 100.0,
        "passed": int(passed),
        "load_time_ms": 1000.0,
        "ttft_ms": 100.0,
        "duration_ms": 2000.0,
        "prompt_tokens": 20,
        "completion_tokens": 40,
        "total_tokens": 60,
        "tokens_per_sec": 20.0,
        "peak_ram_mb": 6000.0,
        "peak_vram_mb": 4000.0,
        "avg_cpu_percent": 30.0,
        "avg_gpu_util_percent": 70.0,
        "raw_output": "output",
        "tool_trace_json": "[]",
        "score_breakdown_json": "{}",
        "error": None,
    }


# --- Blender MCP sandbox ----------------------------------------------------


@pytest.mark.asyncio
async def test_blender_mcp_full_tool_lifecycle() -> None:
    env = build_environment("blender_mcp")
    assert isinstance(env, BlenderMcpEnv)
    assert env.tool_names == {
        "blender_get_scene_info",
        "blender_create_object",
        "blender_set_material",
        "blender_set_camera_and_light",
        "blender_animate_keyframe",
        "blender_render_preview",
    }
    info_schema = next(
        tool
        for tool in env.tools
        if tool["function"]["name"] == "blender_create_object"
    )["function"]["parameters"]["properties"]["location"]
    assert info_schema["type"] == "array"
    assert info_schema["items"] == {"type": "number"}

    initial = await env.execute("blender_get_scene_info", {})
    assert initial["ok"] is True
    assert initial["scene_name"] == "ProductStage"
    assert initial["render_engine"] == "CYCLES"
    assert initial["resolution"] == [1920, 1080]
    assert initial["frame_range"] == [1, 120]
    assert initial["active_camera"] == "Camera"
    assert initial["camera_location"] == [4.0, -4.0, 3.0]
    assert initial["camera_target"] == "Cube"
    assert initial["key_light_energy"] == 250.0
    assert initial["light_color_temp"] == 5600
    assert initial["object_count"] == 1
    assert initial["objects"]["Cube"]["material"] is None

    invalid_mesh = await env.execute(
        "blender_create_object", {"name": "Bad", "mesh_type": "teapot"}
    )
    assert invalid_mesh["ok"] is False
    assert "cube" in invalid_mesh["supported_mesh_types"]
    for mesh_type in ("plane", "torus", "uv_sphere"):
        created = await env.execute(
            "blender_create_object",
            {"name": mesh_type, "mesh_type": mesh_type, "location": [0, 0, 1]},
        )
        assert created["ok"] is True
    assert env.scene_state()["objects"]["torus"]["location"] == [0.0, 0.0, 1.0]

    missing_material = await env.execute(
        "blender_set_material",
        {
            "object_name": "Ghost",
            "color_hex": "#4A90E2",
            "metallic": 0.4,
            "roughness": 0.3,
        },
    )
    assert missing_material["ok"] is False
    assert "Ghost" in missing_material["error"]
    assert "Cube" in missing_material["available_objects"]

    material = await env.execute(
        "blender_set_material",
        {
            "object_name": "torus",
            "color_hex": "4a90e2",
            "metallic": 0.4,
            "roughness": 0.3,
        },
    )
    assert material["ok"] is False
    material = await env.execute(
        "blender_set_material",
        {
            "object_name": "torus",
            "color_hex": "#4A90E2",
            "metallic": 0.4,
            "roughness": 0.3,
        },
    )
    assert material["ok"] is True
    assert material["color_hex"] == "#4a90e2"
    state = env.scene_state()
    assert state["objects"]["torus"]["material"] == "torus_material"
    assert state["materials"]["torus_material"]["metallic"] == 0.4

    bad_material = await env.execute(
        "blender_set_material",
        {
            "object_name": "torus",
            "color_hex": "#4A90E2",
            "metallic": 1.5,
            "roughness": 0.3,
        },
    )
    assert bad_material["ok"] is False

    bad_target = await env.execute(
        "blender_set_camera_and_light",
        {
            "camera_location": [3, -3, 2],
            "look_at_object": "Ghost",
            "key_light_energy": 500.0,
        },
    )
    assert bad_target["ok"] is False
    assert "Cube" in bad_target["available_objects"]
    camera = await env.execute(
        "blender_set_camera_and_light",
        {
            "camera_location": [3, -3, 2],
            "look_at_object": "torus",
            "key_light_energy": 500.0,
            "light_color_temp": 5000,
        },
    )
    assert camera["ok"] is True
    state = env.scene_state()
    assert state["camera_target"] == "torus"
    assert state["camera_location"] == [3.0, -3.0, 2.0]
    assert state["key_light_energy"] == 500.0
    assert state["light_color_temp"] == 5000

    bad_property = await env.execute(
        "blender_animate_keyframe",
        {
            "object_name": "torus",
            "property": "opacity",
            "start_frame": 1,
            "end_frame": 60,
            "start_value": 0.0,
            "end_value": 1.0,
        },
    )
    assert bad_property["ok"] is False
    assert "location" in bad_property["supported_properties"]
    bad_frames = await env.execute(
        "blender_animate_keyframe",
        {
            "object_name": "torus",
            "property": "scale",
            "start_frame": 60,
            "end_frame": 60,
            "start_value": 1.0,
            "end_value": 2.0,
        },
    )
    assert bad_frames["ok"] is False
    assert "greater" in bad_frames["error"]
    keyframe = await env.execute(
        "blender_animate_keyframe",
        {
            "object_name": "torus",
            "property": "rotation_euler",
            "start_frame": 1,
            "end_frame": 120,
            "start_value": 0.0,
            "end_value": 6.28,
        },
    )
    assert keyframe["ok"] is True
    assert env.scene_state()["objects"]["torus"]["keyframes"][0]["property"] == "rotation_euler"

    render = await env.execute("blender_render_preview", {"samples": 16})
    assert render["ok"] is True
    assert render["status"] == "rendered"
    assert render["engine"] == "CYCLES"
    assert render["samples"] == 16
    assert render["render_time_sec"] == 1.42
    assert render["output_path"] == "./renders/productstage_preview.png"
    assert len(env.scene_state()["renders"]) == 1


@pytest.mark.asyncio
async def test_blender_mcp_render_validation() -> None:
    env = BlenderMcpEnv()
    rejected = await env.execute("blender_render_preview", {})
    assert rejected["ok"] is False
    assert "Cube" in rejected["error"]
    assert env.scene_state()["renders"] == []

    await env.execute(
        "blender_create_object", {"name": "Backdrop", "mesh_type": "plane"}
    )
    rejected_samples = await env.execute(
        "blender_render_preview", {"samples": 0}
    )
    assert rejected_samples["ok"] is False
    rendered = await env.execute(
        "blender_render_preview", {"samples": 8, "output_path": "./out.png"}
    )
    assert rendered["ok"] is True
    assert rendered["output_path"] == "./out.png"
    assert env.scene_state()["renders"][0]["engine"] == "CYCLES"


# --- Evaluators -------------------------------------------------------------


def test_evaluator_threejs_gsap_card_rewards_complete_implementation() -> None:
    task = get_task("threejs_gsap_card")
    assert task is not None
    strong = evaluator.evaluate(task, CARD_CODE)
    assert strong.breakdown["web_code_block"] is True
    assert strong.breakdown["threejs_hits"]["mesh"] is True
    assert strong.breakdown["gsap_hits"]["duration"] is True
    assert strong.breakdown["lifecycle_hits"]["dispose"] is True
    assert strong.passed is True
    assert strong.score == strong.max_score == 100.0

    missing = evaluator.evaluate(task, "I cannot build a 3D scene today.")
    assert missing.score == 0.0
    assert missing.passed is False
    assert missing.breakdown["web_code_block"] is False


def test_evaluator_threejs_gsap_stage_rewards_depth_and_interaction() -> None:
    task = get_task("threejs_gsap_stage")
    assert task is not None
    strong = evaluator.evaluate(task, STAGE_CODE)
    assert strong.breakdown["non_empty_lines"] >= 25
    assert len(strong.breakdown["distinct_primitives"]) >= 3
    assert strong.breakdown["picking_hits"]["raycaster"] is True
    assert strong.breakdown["choreography_hits"]["camera_transition"] is True
    assert strong.breakdown["cleanup_hits"]["cancel_animation"] is True
    assert strong.passed is True
    assert strong.score == strong.max_score == 100.0

    shallow = evaluator.evaluate(
        task, "```js\nconst scene = new THREE.Scene();\n```"
    )
    assert shallow.breakdown["web_code_block"] is True
    assert shallow.breakdown["non_empty_lines"] < 25
    assert shallow.score < strong.score
    assert shallow.passed is False


@pytest.mark.asyncio
async def test_evaluator_blender_mcp_verifies_live_state_and_grounding() -> None:
    task = get_task("blender_mcp_scene")
    assert task is not None
    env, trace = await _completed_blender_scene()
    strong = evaluator.evaluate(task, BLENDER_SUMMARY, trace, env)
    assert all(strong.breakdown["required_tools"].values())
    assert strong.breakdown["created_objects"] == ["Backdrop", "Hero"]
    assert strong.breakdown["material_bound"] is True
    assert strong.breakdown["camera_target_updated"] is True
    assert strong.breakdown["keyframes_recorded"] is True
    assert strong.breakdown["render_recorded"] is True
    assert strong.breakdown["grounding_ratio"] > 0.5
    assert strong.passed is True
    assert strong.score > 90.0

    missing = evaluator.evaluate(task, "I could not call the Blender tools.", [], BlenderMcpEnv())
    assert missing.score == 0.0
    assert missing.passed is False

    partial_env = BlenderMcpEnv()
    partial_trace: list[dict[str, Any]] = []
    await _record(partial_env, partial_trace, "blender_get_scene_info", {})
    partial = evaluator.evaluate(
        task, "Scene ProductStage uses CYCLES.", partial_trace, partial_env
    )
    assert partial.score < strong.score
    assert partial.breakdown["created_objects"] == []


# --- Task selection and runner ----------------------------------------------


def test_select_tasks_by_individual_task_ids() -> None:
    single = select_tasks([], ["threejs_gsap_card"])
    assert [task.id for task in single] == ["threejs_gsap_card"]

    reordered = select_tasks([], ["blender_mcp_scene", "threejs_gsap_card"])
    assert [task.id for task in reordered] == [
        "threejs_gsap_card",
        "blender_mcp_scene",
    ]

    assert select_tasks(["scene_3d_blender"], ["threejs_gsap_card"]) == single
    assert [task.id for task in select_tasks(["scene_3d_blender"])] == [
        "threejs_gsap_card",
        "threejs_gsap_stage",
        "blender_mcp_scene",
    ]
    assert select_tasks([], ["does_not_exist"]) == ()
    assert len(select_tasks([])) == len(all_tasks()) == 14


@pytest.mark.asyncio
async def test_runner_rejects_unknown_task_ids(tmp_path: Any, monkeypatch: Any) -> None:
    database = Database(tmp_path / "unknown-tasks.db")
    await database.init_db()
    model = _model("ollama:model-a")

    async def fake_discover() -> tuple[list[DiscoveredModel], dict[str, Any]]:
        return [model], {}

    monkeypatch.setattr(runner_module, "HardwareSampler", _FakeSampler)
    runner = BenchmarkRunner(
        database=database,
        inference=_CodeInference(CARD_CODE),
        lifecycle=_RecordingLifecycle(),
        discover=fake_discover,
    )
    with pytest.raises(ValueError, match="Unknown task ids"):
        await runner.start_run(mode="custom", task_ids=["not_a_task"])
    assert runner.active_run_id is None


@pytest.mark.asyncio
async def test_runner_executes_one_selected_task(tmp_path: Any, monkeypatch: Any) -> None:
    database = Database(tmp_path / "single-task.db")
    await database.init_db()
    model = _model("ollama:model-a")

    async def fake_discover() -> tuple[list[DiscoveredModel], dict[str, Any]]:
        return [model], {}

    monkeypatch.setattr(runner_module, "HardwareSampler", _FakeSampler)
    runner = BenchmarkRunner(
        database=database,
        inference=_CodeInference(CARD_CODE),
        lifecycle=_RecordingLifecycle(),
        discover=fake_discover,
    )
    created = await runner.start_run(
        mode="custom", model_ids=[model.id], task_ids=["threejs_gsap_card"]
    )
    assert created["selected_tasks"] == ["threejs_gsap_card"]
    row = await _wait_for_run(runner, created["id"])
    assert row["status"] == "completed"
    assert row["selected_tasks_json"] == '["threejs_gsap_card"]'

    results = await runner.get_task_results(created["id"])
    assert [result["task_id"] for result in results] == ["threejs_gsap_card"]
    assert results[0]["passed"] == 1


# --- Advisor, exporter, and API ---------------------------------------------


def test_advisor_and_csv_export_include_best_3d_blender() -> None:
    results = [
        _result_row(
            model_id="ollama:scene-model",
            task_id="threejs_gsap_card",
            category="scene_3d_web",
            score=95,
        ),
        _result_row(
            model_id="ollama:scene-model",
            task_id="blender_mcp_scene",
            category="blender_mcp",
            score=91,
        ),
        _result_row(
            model_id="lmstudio:other-model",
            task_id="threejs_gsap_card",
            category="scene_3d_web",
            score=40,
            passed=False,
        ),
        _result_row(
            model_id="lmstudio:other-model",
            task_id="blender_mcp_scene",
            category="blender_mcp",
            score=45,
            passed=False,
        ),
    ]
    report = advisor.build_report(results)
    assert "best_3d_blender" in report["winners"]
    assert report["winners"]["best_3d_blender"]["model_id"] == "ollama:scene-model"
    assert "Three.js" in advisor.CATEGORY_LABELS["scene_3d_web"]
    assert "Blender" in advisor.CATEGORY_LABELS["blender_mcp"]

    assert "best_3d_blender" in exporter.WINNER_TAGS
    csv_text = exporter.export_leaderboard_csv(report)
    rows = list(csv.reader(io.StringIO(csv_text)))
    tag_index = rows[0].index("winner_tags")
    tags = {row[0]: row[tag_index] for row in rows[1:]}
    assert "best_3d_blender" in tags["ollama:scene-model"]
    assert "best_3d_blender" not in tags["lmstudio:other-model"]


@pytest.fixture
def api_client(monkeypatch: Any) -> Any:
    async def fake_init_db() -> None:
        return None

    monkeypatch.setattr(app_main, "init_db", fake_init_db)
    with TestClient(app_main.app) as client:
        yield client


def test_api_persists_selected_tasks(api_client: TestClient, monkeypatch: Any) -> None:
    captured: dict[str, Any] = {}
    created = {
        "id": "run-tasks",
        "created_at": "2026-01-01T00:00:00Z",
        "finished_at": None,
        "status": "running",
        "mode": "custom",
        "selected_models": ["ollama:model-a"],
        "selected_suites": [],
        "selected_tasks": ["threejs_gsap_card"],
        "summary": None,
        "error": None,
    }
    row = {
        "id": "run-tasks",
        "created_at": "2026-01-01T00:00:00Z",
        "finished_at": None,
        "status": "running",
        "mode": "custom",
        "selected_models_json": '["ollama:model-a"]',
        "selected_suites_json": "[]",
        "selected_tasks_json": '["threejs_gsap_card"]',
        "summary_json": None,
        "error": None,
    }

    async def fake_start(
        mode: str,
        model_ids: Any = None,
        suite_ids: Any = None,
        task_ids: Any = None,
    ) -> dict[str, Any]:
        captured["task_ids"] = task_ids
        return created

    async def fake_list(limit: int = 100) -> list[dict[str, Any]]:
        return [row]

    async def fake_get(run_id: str) -> dict[str, Any] | None:
        return row if run_id == "run-tasks" else None

    async def fake_task_results(run_id: str) -> list[dict[str, Any]]:
        return []

    monkeypatch.setattr(routes.benchmark_runner, "start_run", fake_start)
    monkeypatch.setattr(routes.benchmark_runner, "list_runs", fake_list)
    monkeypatch.setattr(routes.benchmark_runner, "get_run", fake_get)
    monkeypatch.setattr(routes.benchmark_runner, "get_task_results", fake_task_results)

    suites = api_client.get("/api/benchmarks/suites")
    assert suites.status_code == 200
    assert suites.json()["total_tasks"] == 14

    response = api_client.post(
        "/api/benchmarks/runs",
        json={"mode": "custom", "model_ids": ["ollama:model-a"], "task_ids": ["threejs_gsap_card"]},
    )
    assert response.status_code == 201
    assert captured["task_ids"] == ["threejs_gsap_card"]
    assert response.json()["selected_tasks"] == ["threejs_gsap_card"]

    listed = api_client.get("/api/benchmarks/runs")
    assert listed.status_code == 200
    assert listed.json()[0]["selected_tasks"] == ["threejs_gsap_card"]

    detail = api_client.get("/api/benchmarks/runs/run-tasks")
    assert detail.status_code == 200
    assert detail.json()["selected_tasks"] == ["threejs_gsap_card"]


@pytest.mark.asyncio
async def test_selected_tasks_round_trip_through_database(tmp_path: Any) -> None:
    """A real DB write/read must preserve the selected task ids."""
    database = Database(tmp_path / "selected-tasks.db")
    await database.init_db()
    await database.create_run(
        run_id="round-trip",
        created_at="2026-12-13T00:00:00+00:00",
        status="running",
        mode="custom",
        selected_models_json="[]",
        selected_suites_json="[]",
        selected_tasks_json=json.dumps(["threejs_gsap_card"]),
    )
    stored = await database.get_run("round-trip")
    assert stored is not None
    from app.schemas import BenchmarkRunSummary

    assert BenchmarkRunSummary.from_row(stored).selected_tasks == [
        "threejs_gsap_card"
    ]
