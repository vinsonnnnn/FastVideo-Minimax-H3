"""Regression tests for 04 资产图 project selection & Canvas turnaround idempotency."""

from __future__ import annotations

import io
import json
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

GATEWAY_DIR = Path(__file__).resolve().parent
if str(GATEWAY_DIR) not in sys.path:
    sys.path.insert(0, str(GATEWAY_DIR))


def test_visual_assets_project_selector_frontend_behavior():
    """Verify 04 资产图 project switching, polling race protection, dangling activeId, and focus guard."""
    script = r"""
import fs from 'node:fs';
import path from 'node:path';
import assert from 'node:assert/strict';

const base = process.argv[1];
const prodSrc = fs.readFileSync(path.join(base, 'panel_branding/studio-production.js'), 'utf8')
  .replace(/from '\/studio-request-id\.js(?:\?v=[^']+)?'/, `from 'file://${path.join(base, 'panel_branding/studio-request-id.js')}'`)
  .replace(/from '\/studio-visual-assets\.js(?:\?v=[^']+)?'/, `from 'file://${path.join(base, 'panel_branding/studio-visual-assets.js')}'`);

const tmpProd = path.join('/tmp', `studio-production-test-${process.pid}.mjs`);
fs.writeFileSync(tmpProd, prodSrc);

const listeners = new Map();
const intervals = [];
const storage = new Map();
let activeElement = null;
let confirmAnswer = true;
const toasts = [];
let refreshCount = 0;

globalThis.localStorage = {
  getItem: k => storage.get(k) ?? null,
  setItem: (k, v) => storage.set(k, String(v)),
};
globalThis.window = {
  __LICHTV_RATIOS__: [{ key: '16:9 (Widescreen)', w: 16, h: 9, label: '16:9' }],
  lichtvDiagnostic: () => {},
  lichtvConnectors: { load: async () => {}, routeBox: () => '', voiceLabel: () => '' },
  dispatchEvent: () => {},
};
globalThis.confirm = () => confirmAnswer;
globalThis.setInterval = (fn, ms) => { intervals.push({ fn, ms }); return intervals.length; };
globalThis.document = {
  get activeElement() { return activeElement; },
  addEventListener(type, fn) {
    if (!listeners.has(type)) listeners.set(type, []);
    listeners.get(type).push(fn);
  },
  querySelector() { return null; },
  querySelectorAll() { return []; },
  createElement() { return { innerHTML: '', content: { firstElementChild: null } }; },
};

const projects = [
  { id: 'proj-a', title: '项目 A', visual_style: { name: '写实电影' }, production_assets: [{ key: 'char_a', kind: 'character', name: '角色A', description: 'A', image_ids: [] }], nodes: [] },
  { id: 'proj-b', title: '项目 B', visual_style: { name: '赛博朋克' }, production_assets: [{ key: 'char_b', kind: 'character', name: '角色B', description: 'B', image_ids: [] }], nodes: [] },
];

let canvasActiveId = 'deleted-project-id';
let delayNextCanvas = false;
let resolveDelayedCanvas = null;

globalThis.fetch = async (url) => {
  if (url === '/api/h3-canvas') {
    if (delayNextCanvas) {
      delayNextCanvas = false;
      await new Promise(r => { resolveDelayedCanvas = r; });
    }
    return { ok: true, json: async () => ({ files: { canvas: { activeId: canvasActiveId, projects } } }) };
  }
  if (url === '/studio-api/library') {
    return { ok: true, json: async () => ({ scripts: [{ id: 's1', title: '未命名剧本' }], providers: [], defaults: {}, stage_models: {}, platform_text_ready: false }) };
  }
  if (url === '/studio-api/canvas/assets') {
    return { ok: true, json: async () => ({ items: [] }) };
  }
  if (url === '/studio-api/production/image-workflows') {
    return { ok: true, json: async () => ({ items: [] }) };
  }
  if (url === '/studio-api/accounts/jobs') {
    return { ok: true, json: async () => ({ items: [] }) };
  }
  if (url === '/studio-api/accounts/workflows') {
    return { ok: true, json: async () => ({ items: [] }) };
  }
  if (url === '/studio-api/canvas/import-script') {
    return { ok: false, json: async () => ({ detail: '请填写剧本正文；单次导入最多200个场景' }) };
  }
  throw new Error('Unexpected URL: ' + url);
};

try {
  const { createProduction } = await import(`file://${tmpProd}`);
  const prod = createProduction({
    toast: (msg) => toasts.push(msg),
    modal: () => ({}),
    refresh: () => { refreshCount++; },
    go: () => {},
    openCanvas: () => {},
    openExport: () => {},
    textModels: () => {},
    imageModels: () => {},
  });

  // 1. Dangling activeId falls back cleanly to first valid project instead of undefined.
  await prod.enter('asset-plan');
  assert.equal(prod.projectId(), 'proj-a');
  assert.equal(prod.state.assets[0].name, '角色A');
  const html = prod.render('asset-plan');
  assert.match(html, /<option value="" disabled>选择项目<\/option>/);
  assert.match(html, /<option value="proj-a" selected>项目 A<\/option>/);
  assert.match(html, /<option value="proj-b" >项目 B<\/option>/);

  // 2. Switching to proj-b updates state & UI synchronously even while network load is slow,
  //    and background setInterval polling CANNOT clobber the in-flight foreground switch!
  delayNextCanvas = true;
  const beforeRefresh = refreshCount;
  const selectEl = {
    value: 'proj-b',
    dataset: {},
    matches: (sel) => sel === '[data-pd-project]',
  };
  for (const fn of listeners.get('change') || []) {
    fn({ target: selectEl });
  }
  // Immediate synchronous update before network resolves:
  assert.equal(prod.projectId(), 'proj-b');
  assert.equal(prod.state.assets[0].name, '角色B');
  assert.equal(refreshCount, beforeRefresh + 1);

  // Trigger background poll while foreground load is still pending:
  for (const iv of intervals) iv.fn();
  // Resolve the foreground load and flush microtasks:
  resolveDelayedCanvas();
  await new Promise(r => setTimeout(r, 20));
  assert.equal(prod.projectId(), 'proj-b');
  assert.equal(prod.state.assets[0].name, '角色B');
  assert.ok(refreshCount >= beforeRefresh + 2, 'foreground load must not be dropped by background poll');

  // 3. Selecting empty placeholder restores current projectId without clearing state.
  selectEl.value = '';
  for (const fn of listeners.get('change') || []) fn({ target: selectEl });
  assert.equal(selectEl.value, 'proj-b');
  assert.equal(prod.projectId(), 'proj-b');

  // 4. Dirty cancel restores dropdown value to current projectId.
  prod.state.dirty = true;
  confirmAnswer = false;
  selectEl.value = 'proj-a';
  for (const fn of listeners.get('change') || []) fn({ target: selectEl });
  assert.equal(selectEl.value, 'proj-b');
  assert.equal(prod.projectId(), 'proj-b');
  prod.state.dirty = false;

  // 5. Failed script import resets [data-pd-script] back to current project's script_id.
  const scriptEl = {
    value: 's1',
    dataset: {},
    matches: (sel) => sel === '[data-pd-script]',
  };
  for (const fn of listeners.get('change') || []) fn({ target: scriptEl });
  await new Promise(r => setTimeout(r, 20));
  assert.equal(scriptEl.value, '');
  assert.ok(toasts.some(m => m.includes('请填写剧本正文')));

  console.log('FRONTEND_TESTS_OK');
} finally {
  fs.rmSync(tmpProd, { force: true });
}
"""
    proc = subprocess.run(
        ["node", "--input-type=module", "-e", script, str(GATEWAY_DIR)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"Node test failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert "FRONTEND_TESTS_OK" in proc.stdout


def test_visual_assets_batch_generate_and_missing_auto_chunking():
    """Verify 生成已选 >20 项 auto-chunks cleanly and 补齐待出图设定 auto-submits first 20 without polluting selection."""
    script = r"""
import fs from 'node:fs';
import path from 'node:path';
import assert from 'node:assert/strict';

const base = process.argv[1];
const prodSrc = fs.readFileSync(path.join(base, 'panel_branding/studio-production.js'), 'utf8')
  .replace(/from '\/studio-request-id\.js(?:\?v=[^']+)?'/, `from 'file://${path.join(base, 'panel_branding/studio-request-id.js')}'`)
  .replace(/from '\/studio-visual-assets\.js(?:\?v=[^']+)?'/, `from 'file://${path.join(base, 'panel_branding/studio-visual-assets.js')}'`);

const tmpProd = path.join('/tmp', `studio-production-batch-${process.pid}.mjs`);
fs.writeFileSync(tmpProd, prodSrc);

const listeners = new Map();
const storage = new Map();
const toasts = [];
const requests = [];

globalThis.localStorage = { getItem: k => storage.get(k) ?? null, setItem: (k, v) => storage.set(k, String(v)) };
globalThis.window = {
  __LICHTV_RATIOS__: [{ key: '1:1 (Square)', w: 1, h: 1, label: '1:1' }],
  lichtvDiagnostic: () => {},
  lichtvConnectors: { load: async () => {}, routeBox: () => '', voiceLabel: () => '' },
  dispatchEvent: () => {},
};
globalThis.confirm = () => true;
globalThis.setInterval = () => 1;
globalThis.document = {
  activeElement: null,
  addEventListener(type, fn) {
    if (!listeners.has(type)) listeners.set(type, []);
    listeners.get(type).push(fn);
  },
  querySelector() { return null; },
  querySelectorAll() { return []; },
  createElement() { return { innerHTML: '', content: { firstElementChild: null } }; },
};

const manyAssets = Array.from({ length: 26 }, (_, i) => ({
  key: `a_${i + 1}`, kind: 'location', name: `场景${i + 1}`, description: 'd', image_ids: [],
}));
const projects = [{ id: 'p26', title: '26项测试', visual_style: { name: '写实电影' }, production_assets: manyAssets, nodes: [] }];

globalThis.fetch = async (url, opts = {}) => {
  requests.push({ url, method: opts.method || 'GET', body: opts.body ? JSON.parse(opts.body) : null });
  if (url === '/api/h3-canvas') return { ok: true, json: async () => ({ files: { canvas: { activeId: 'p26', projects } } }) };
  if (url === '/studio-api/library') return { ok: true, json: async () => ({ scripts: [], providers: [], defaults: {}, stage_models: {}, platform_text_ready: false }) };
  if (url === '/studio-api/canvas/assets') return { ok: true, json: async () => ({ items: [] }) };
  if (url === '/studio-api/production/image-workflows') return { ok: true, json: async () => ({ items: [] }) };
  if (url === '/studio-api/accounts/jobs') return { ok: true, json: async () => ({ items: [] }) };
  if (url === '/studio-api/accounts/workflows') return { ok: true, json: async () => ({ items: [] }) };
  if (url === '/studio-api/production/asset-jobs') return { ok: true, json: async () => ({ items: [] }) };
  throw new Error('Unexpected URL: ' + url);
};

try {
  const { createProduction } = await import(`file://${tmpProd}`);
  const prod = createProduction({
    toast: (msg) => toasts.push(msg),
    modal: () => ({}),
    refresh: () => {},
    go: () => {},
    openCanvas: () => {},
    openExport: () => {},
    textModels: () => {},
    imageModels: () => {},
  });
  await prod.enter('asset-plan');
  const html = prod.render('asset-plan');
  assert.match(html, /补齐待出图设定 \(26\)/);

  // 1. Clicking 补齐待出图设定 with 26 missing items submits first 20 cleanly without calling PUT /assets
  requests.length = 0;
  const clickMissing = {
    dataset: { va: 'generate-missing' },
    closest: (sel) => (sel.includes('[data-va]') ? clickMissing : null),
  };
  for (const fn of listeners.get('click') || []) fn({ target: clickMissing });
  await new Promise(r => setTimeout(r, 30));

  const assetJobPosts = requests.filter(r => r.url === '/studio-api/production/asset-jobs');
  assert.equal(assetJobPosts.length, 1);
  assert.equal(assetJobPosts[0].body.asset_keys.length, 20);
  assert.equal(requests.filter(r => r.method === 'PUT').length, 0, 'must skip redundant saveAssets when not dirty');
  assert.equal(prod.state.selected.size, 0);
  assert.equal(prod.state.busy, false);
  assert.ok(toasts.some(m => m.includes('已先提交前 20 项入队')));

  // 2. Selecting all 26 items and clicking 生成已选 26 项 auto-chunks into 20 + 6
  requests.length = 0;
  prod.state.selected = new Set(manyAssets.map(a => a.key));
  const clickBatch = {
    dataset: { pd: 'generate-assets' },
    closest: (sel) => (sel.includes('[data-pd]') ? clickBatch : null),
  };
  for (const fn of listeners.get('click') || []) fn({ target: clickBatch });
  await new Promise(r => setTimeout(r, 30));

  const batchPosts = requests.filter(r => r.url === '/studio-api/production/asset-jobs');
  assert.equal(batchPosts.length, 2);
  assert.equal(batchPosts[0].body.asset_keys.length, 20);
  assert.equal(batchPosts[1].body.asset_keys.length, 6);
  assert.notEqual(batchPosts[0].body.idempotency_key, batchPosts[1].body.idempotency_key);
  assert.equal(prod.state.selected.size, 0);
  assert.equal(prod.state.busy, false);

  console.log('BATCH_TESTS_OK');
} finally {
  fs.rmSync(tmpProd, { force: true });
}
"""
    proc = subprocess.run(
        ["node", "--input-type=module", "-e", script, str(GATEWAY_DIR)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"Node batch test failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert "BATCH_TESTS_OK" in proc.stdout


def test_canvas_turnaround_backfill_is_idempotent_and_read_only_on_repeat(tmp_path):
    """Verify GET /studio-api/canvas/assets never duplicates turnaround views or opens write locks on repeat polls."""
    Image = pytest.importorskip("PIL.Image")
    import studio_accounts
    import studio_canvas

    accounts = studio_accounts.Accounts(tmp_path / "accounts.sqlite3")
    runtime = SimpleNamespace(accounts=accounts)
    canvas = studio_canvas.Canvas(accounts, runtime)

    uid = "u_turnaround_test"
    proj_id = "p_turnaround"
    media_id = "m_turnaround_1"

    # Seed a wide 4-panel turnaround PNG on disk
    media_file = tmp_path / "turnaround.png"
    img = Image.new("RGB", (800, 400), color=(40, 80, 120))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    media_file.write_bytes(buf.getvalue())
    runtime.open_media = lambda media_row: io.BytesIO(media_file.read_bytes())

    with accounts.transaction() as db:
        db.execute(
            "INSERT INTO media(id, user_id, path, kind, job_id) VALUES(?,?,?,?,?)",
            (media_id, uid, "/output/turnaround.png", "output", "job_t4"),
        )
        store = {
            "activeId": proj_id,
            "projects": [
                {
                    "id": proj_id,
                    "title": "测试项目",
                    "nodes": [],
                    "production_assets": [
                        {"key": "char_1", "kind": "character", "name": "角色1", "description": "desc", "image_ids": []}
                    ],
                }
            ],
        }
        db.execute(
            "INSERT INTO canvas_files(user_id, name, payload, updated_at) VALUES(?,?,?,?)",
            (uid, "canvas", json.dumps(store, ensure_ascii=False), time.time()),
        )
        db.execute(
            "INSERT INTO jobs(id, user_id, idem, body_hash, workflow, seconds, cost, payload, status, result, created_at, updated_at, context_json) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                "job_t4",
                uid,
                "idem_t4",
                "hash_t4",
                "API-T4-角色三视图",
                0,
                0,
                "{}",
                "done",
                json.dumps(
                    {"results": [{"type": "image", "url": f"/studio-api/accounts/media/{media_id}", "raw": {"filename": "t4.png"}}]}
                ),
                time.time(),
                time.time(),
                json.dumps({"project_id": proj_id, "asset_key": "char_1", "asset_view": "turnaround"}),
            ),
        )

    # First call: creates 1 main turnaround asset + 4 cropped views = 5 assets total.
    items_first = canvas.assets(uid)
    assert len(items_first) == 5

    # Subsequent calls MUST NOT create any duplicate rows AND MUST NOT open any SQLite write transactions!
    tx_calls = 0
    orig_tx = accounts.transaction

    def counted_tx():
        nonlocal tx_calls
        tx_calls += 1
        return orig_tx()

    accounts.transaction = counted_tx
    try:
        items_second = canvas.assets(uid)
        items_third = canvas.assets(uid)
    finally:
        accounts.transaction = orig_tx

    assert len(items_second) == 5
    assert len(items_third) == 5
    assert tx_calls == 0, f"Repeat canvas.assets() opened {tx_calls} write transactions!"
