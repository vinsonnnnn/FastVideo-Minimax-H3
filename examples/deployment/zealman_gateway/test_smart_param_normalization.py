"""Regression tests for smart parameter auto-normalization and LLM truncation auto-recovery."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

GATEWAY_DIR = Path(__file__).resolve().parent
if str(GATEWAY_DIR) not in sys.path:
    sys.path.insert(0, str(GATEWAY_DIR))


def test_director_plan_auto_normalizes_and_recovers_from_truncation(tmp_path):
    """Verify Director.plan() auto-fixes mismatched total_seconds and auto-retries with fewer shots on truncation."""
    import studio_accounts
    import studio_canvas
    import studio_director
    import studio_story

    accounts = studio_accounts.Accounts(tmp_path / "accounts.sqlite3")
    runtime = SimpleNamespace(accounts=accounts)
    canvas = studio_canvas.Canvas(accounts, runtime)

    uid = "u_smart_dir"
    proj_id = "p_smart_dir"
    script_id = "s_smart_dir"

    calls = []

    def fake_remote_json(provider, path, payload):
        calls.append(payload)
        user_msg = json.loads(payload["messages"][1]["content"])
        max_cards = user_msg["max_cards"]
        if len(calls) == 1:
            # Simulate LLM output truncation on first attempt (e.g., 12 shots too long)
            return {
                "choices": [
                    {
                        "message": {"content": '{"type":"card","shot":1'},
                        "finish_reason": "length",
                    }
                ]
            }
        # Succeed on automatic retry with reduced shot_count (6 shots)
        lines = [
            json.dumps(
                {
                    "no": i + 1,
                    "duration": 5,
                    "duration_reason": "节奏测试",
                    "prompt": (
                        "subject_definitions:\n@角色A — 黑衣青年\n\n"
                        f"summary:\n场景{i + 1}\n\n"
                        "retention_analysis:\n连贯\n\n"
                        f"detailed_description:\n[Shot 1] @角色A 在室内对话 {i + 1}\n\n"
                        "overall_soundscape:\n室内环境音\n\n"
                        "non_diegetic_music:\n轻缓配乐"
                    ),
                },
                ensure_ascii=False,
            )
            for i in range(min(3, max_cards))
        ]
        return {"choices": [{"message": {"content": "\n".join(lines)}, "finish_reason": "stop"}]}

    project_data = {
        "id": proj_id,
        "title": "智能修正测试",
        "script_id": script_id,
        "visual_style": {"id": "cinematic", "name": "写实电影", "prompt": "Cinematic realism."},
        "production_assets": [
            {"key": "char_1", "kind": "character", "name": "角色A", "description": "黑衣青年", "image_ids": ["img1"]}
        ],
        "nodes": [],
    }
    canvas.project = lambda owner, pid: project_data
    canvas.script = lambda owner, sid: {"id": script_id, "title": "测试剧本", "text": "第一场 室内\n角色A说话。"}

    saved_holder = {}

    def fake_save_shots(owner, pid, shots, new_plan=False, before_save=None):
        if before_save:
            before_save(project_data)
        saved_holder["shots"] = shots
        return project_data

    story_stub = SimpleNamespace(
        model=lambda body, stage=None: ({"id": "p1"}, "test-model"),
        services={"remote_json": fake_remote_json},
        save_shots=fake_save_shots,
    )
    app = SimpleNamespace(state=SimpleNamespace(story=story_stub))
    runtime.canvas = canvas
    director = studio_director.Director(app, runtime)

    # Submit intentionally mismatched params: mode='time', shot_count=12, seconds=5 -> max total is 60,
    # but user typed total_seconds=120; PLUS attempt 1 truncates and must auto-retry with 6 shots!
    body = studio_story.StoryboardPlan(
        project_id=proj_id,
        skill_id="h3-storyboard-director",
        mode="time",
        shot_count=12,
        seconds=5,
        total_seconds=120,
    )
    res = director.plan({"id": uid}, body)

    assert len(calls) == 2, f"Expected 1 truncation retry, got {len(calls)} calls"
    first_req = json.loads(calls[0]["messages"][1]["content"])
    second_req = json.loads(calls[1]["messages"][1]["content"])
    # Attempt 1 auto-capped total_seconds from 120 -> 60 (12 * 5)
    assert first_req["storyboard_settings"]["total_seconds"] == 60
    assert first_req["max_cards"] == 12
    # Attempt 2 auto-reduced shot_count from 12 -> 6 and cleared incompatible total_seconds
    assert second_req["max_cards"] == 6
    assert second_req["storyboard_settings"]["total_seconds"] is None
    assert len(saved_holder["shots"]) == 3
    assert any("自动调整为 60 秒" in note for note in res["adjustments"])
    assert any("从 12 调整为 6" in note for note in res["adjustments"])


def test_storyboard_preset_auto_clamps_total_seconds():
    import studio_story

    preset = studio_story.StoryboardPreset(
        name="快节奏",
        custom_skill="多特写",
        mode="time",
        shot_count=8,
        seconds=5,
        total_seconds=120,
    )
    vals = preset.values()
    assert vals["total_seconds"] == 40


def test_frontend_storyboard_and_adapt_dialogs_syntax_and_auto_normalize():
    """Verify studio-production.js and studio-workspace.js compile cleanly and auto-normalize invalid inputs."""
    for rel in ("panel_branding/studio-production.js", "panel_branding/studio-workspace.js"):
        chk = subprocess.run(["node", "--check", str(GATEWAY_DIR / rel)], capture_output=True, text=True)
        assert chk.returncode == 0, f"node --check failed for {rel}: {chk.stderr}"

    script = r"""
import fs from 'node:fs';
import path from 'node:path';
import assert from 'node:assert/strict';

const base = process.argv[1];
const prodSrc = fs.readFileSync(path.join(base, 'panel_branding/studio-production.js'), 'utf8')
  .replace(/from '\/studio-request-id\.js(?:\?v=[^']+)?'/, `from 'file://${path.join(base, 'panel_branding/studio-request-id.js')}'`)
  .replace(/from '\/studio-visual-assets\.js(?:\?v=[^']+)?'/, `from 'file://${path.join(base, 'panel_branding/studio-visual-assets.js')}'`);

const tmpProd = path.join('/tmp', `studio-production-norm-${process.pid}.mjs`);
fs.writeFileSync(tmpProd, prodSrc);

const storage = new Map();
const toasts = [];
let postedStoryboard = null;
let capturedSubmit = null;

globalThis.localStorage = { getItem: k => storage.get(k) ?? null, setItem: (k, v) => storage.set(k, String(v)) };
globalThis.window = {
  __LICHTV_RATIOS__: [{ key: '16:9 (Widescreen)', w: 16, h: 9, label: '16:9' }],
  lichtvDiagnostic: () => {},
  lichtvConnectors: { load: async () => {}, routeBox: () => '', voiceLabel: () => '' },
  dispatchEvent: () => {},
};
globalThis.setInterval = () => 1;
const listeners = new Map();
globalThis.document = {
  activeElement: null,
  addEventListener(t, fn) {
    if (!listeners.has(t)) listeners.set(t, []);
    listeners.get(t).push(fn);
  },
  querySelector() { return null; },
  querySelectorAll() { return []; },
};

const mkField = (value) => ({
  value: String(value),
  listeners: {},
  addEventListener(t, fn) { this.listeners[t] = fn; },
  querySelector() { return { replaceChildren() {}, hidden: false }; },
});

const fields = {
  mode: mkField('time'),
  base_mode: mkField('time'),
  count: mkField('25'),
  seconds: mkField('5'),
  total: mkField('200'),
  custom_skill: mkField(''),
  preset_name: mkField(''),
};
const noticeEl = { hidden: true, textContent: '' };
const submitBtn = { textContent: '生成分镜正文' };
const fakeForm = {
  noValidate: false,
  elements: fields,
  querySelector(sel) {
    if (sel === '[data-plan-notice]') return noticeEl;
    if (sel === '[type="submit"]') return submitBtn;
    if (sel === '[data-preset-base]') return { hidden: true };
    return null;
  },
  querySelectorAll() { return []; },
};

globalThis.fetch = async (url, opts = {}) => {
  if (url.includes('/storyboard-source')) {
    return {
      ok: true,
      json: async () => ({
        script: { title: '剧1', skill: null, target_seconds: 80 },
        assets: { count: 2, illustrated: 2, origin: 'current', skill: null },
        style: { name: '写实电影' },
        settings: { mode: 'time', shot_count: 12, seconds: 5, total_seconds: null },
      }),
    };
  }
  if (url.includes('/storyboard-presets')) return { ok: true, json: async () => ({ items: [] }) };
  if (url === '/studio-api/production/storyboard') {
    postedStoryboard = JSON.parse(opts.body);
    return { ok: true, json: async () => ({ project: {}, adjustments: ['已自动优化'] }) };
  }
  if (url === '/api/h3-canvas') {
    return { ok: true, json: async () => ({ files: { canvas: { activeId: 'p1', projects: [{ id: 'p1', title: 'P1', production_assets: [{ key: 'a1', kind: 'character', name: 'A', description: 'd', image_ids: [] }], nodes: [] }] } } }) };
  }
  if (url === '/studio-api/library') return { ok: true, json: async () => ({ scripts: [], providers: [], defaults: { text: { model: 'm' } }, stage_models: {}, platform_text_ready: false }) };
  if (url === '/studio-api/canvas/assets') return { ok: true, json: async () => ({ items: [] }) };
  if (url === '/studio-api/production/image-workflows') return { ok: true, json: async () => ({ items: [] }) };
  if (url === '/studio-api/accounts/jobs') return { ok: true, json: async () => ({ items: [] }) };
  if (url === '/studio-api/accounts/workflows') return { ok: true, json: async () => ({ items: [] }) };
  if (url.includes('/videos')) return { ok: true, json: async () => ({ items: [], total_shots: 0 }) };
  throw new Error('Unexpected URL: ' + url);
};

try {
  const { createProduction } = await import(`file://${tmpProd}`);
  const prod = createProduction({
    toast: (msg) => toasts.push(msg),
    modal: (_title, _html, onSubmit) => {
      capturedSubmit = onSubmit;
      return { querySelector: () => fakeForm };
    },
    refresh: () => {},
    go: () => {},
    openCanvas: () => {},
    openExport: () => {},
    textModels: () => {},
    imageModels: () => {},
  });
  await prod.enter('storyboard');
  const btn = { dataset: { pd: 'plan-shots' }, closest: (sel) => (sel.includes('[data-pd]') ? btn : null) };
  for (const fn of listeners.get('click') || []) fn({ target: btn });
  await new Promise(r => setTimeout(r, 30));
  assert.ok(capturedSubmit, 'storyboardDialog must open modal');
  assert.equal(fakeForm.noValidate, true);
  await capturedSubmit();
  // count=25 clamped to 20; mode=time + seconds=5 -> total=200 clamped to 20*5=100
  assert.equal(postedStoryboard.shot_count, 20);
  assert.equal(postedStoryboard.total_seconds, 100);
  assert.equal(fields.count.value, '20');
  assert.equal(fields.total.value, '100');
  assert.equal(noticeEl.hidden, false);
  assert.ok(toasts.some(t => t.includes('已自动修正参数')));
  assert.ok(toasts.some(t => t.includes('已自动优化')));
  console.log('SMART_NORM_FRONTEND_OK');
} finally {
  fs.rmSync(tmpProd, { force: true });
}
"""
    proc = subprocess.run(["node", "--input-type=module", "-e", script, str(GATEWAY_DIR)], capture_output=True, text=True)
    assert proc.returncode == 0, f"Node check failed:\n{proc.stdout}\n{proc.stderr}"
    assert "SMART_NORM_FRONTEND_OK" in proc.stdout
