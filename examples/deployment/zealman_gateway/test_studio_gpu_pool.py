"""Real HTTP fake GPUs: routing, independent queues, ambiguous POSTs and media.

CPU only. These nodes simulate the panel protocol, not GPU inference or quality.
"""
import concurrent.futures
import io
import json
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
import urllib.parse

import pytest
from fastapi.testclient import TestClient

from test_studio_story import env
from test_studio_canvas import image_bytes, plan
from studio_accounts import Generation, COOKIE
from studio_canvas import TEXT_WORKFLOW, REFERENCE_WORKFLOW
from studio_gpu_pool import Fleet, NodeInput, PoolInput
from studio_operations import create_software_admin


class FakeGPU:
    def __init__(self, name):
        self.name, self.online, self.jobs, self.uploads = name, True, [], []
        self.workflows = [TEXT_WORKFLOW, REFERENCE_WORKFLOW, 'API-B18-Qwenimage2.1']
        self.done, self.ambiguous, self.external_load, self.key = False, False, 0, ''
        self.barrier = None
        self.media = b'fake-video-' + name.encode()
        owner = self
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass
            def reply(self, body, code=200, kind='application/json'):
                self.send_response(code)
                self.send_header('Content-Type', kind)
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            def auth(self):
                if owner.key and self.headers.get('Authorization') != 'Bearer ' + owner.key:
                    self.reply(b'{}', 401)
                    return False
                return True
            def do_GET(self):
                if not self.auth():
                    return
                if not owner.online:
                    self.reply(b'{}', 503)
                    return
                path = self.path.split('?', 1)[0]
                if path == '/api/comfy/status':
                    value = {'running': True}
                elif path == '/api/comfy/proxy/queue':
                    value = {'queue_running': [[0, 'external']] * owner.external_load, 'queue_pending': []}
                elif path == '/api/workflow/list':
                    value = {'workflows': [{'id': w} for w in owner.workflows]}
                elif path == '/api/workflow/result':
                    value = {'pending': False, 'results': [{'type': 'video', 'url': '/output/result.mp4'}]} if owner.done else {'pending': True}
                elif path.startswith('/output/'):
                    self.reply(owner.media, kind='video/mp4')
                    return
                else:
                    self.reply(b'{}', 404)
                    return
                self.reply(json.dumps(value).encode())
            def do_POST(self):
                if not self.auth():
                    return
                raw = self.rfile.read(int(self.headers['Content-Length']))
                if self.path == '/api/comfy/upload/file':
                    owner.uploads.append(raw)
                    self.reply(json.dumps({'name': owner.name + '-ref-' + str(len(owner.uploads)) + '.png'}).encode())
                    return
                if self.path == '/api/workflow/generate':
                    owner.jobs.append(json.loads(raw))
                    if owner.barrier:
                        owner.barrier.wait(timeout=4)
                    if owner.ambiguous:
                        self.connection.shutdown(socket.SHUT_RDWR)
                        self.connection.close()
                        return
                    self.reply(json.dumps({'prompt_id': owner.name + '-prompt-' + str(len(owner.jobs))}).encode())
                    return
                self.reply(b'{}', 404)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.url = 'http://127.0.0.1:' + str(self.server.server_port)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def pool(env):
    one, two, studio, monkeypatch = env
    first, second = FakeGPU('one'), FakeGPU('two')
    runtime = studio.app.state.account_runtime
    runtime.panel = first.url
    runtime.catalog.append(plan(REFERENCE_WORKFLOW, True, True))
    fleet = runtime.fleet
    all_workflows = [p['id'] for p in runtime.catalog]
    fleet.save(PoolInput(nodes=[NodeInput(id='primary', name='5090 one', base_url=first.url, enabled=True, workflows=all_workflows),
        NodeInput(id='second', name='5090 two', base_url=second.url, enabled=True, workflows=all_workflows)]))
    yield SimpleNamespace(one=one, two=two, studio=studio, runtime=runtime, fleet=fleet,
                          first=first, second=second, accounts=runtime.accounts)
    first.close()
    second.close()


def submit(pool, client=None, workflow=TEXT_WORKFLOW, key=None, **values):
    result = (client or pool.one).post('/accounts/jobs', json={
        'workflow_id': workflow, 'prompt': 'A quiet room, slow camera movement',
        'seconds': 5, 'idempotency_key': key or 'gpu-job-' + str(time.time_ns()), **values})
    assert result.status_code == 200, result.text
    return result.json()


def row(pool, identifier):
    return pool.accounts.rows('SELECT * FROM jobs WHERE id=?', (identifier,))[0]


def test_two_http_gpus_submit_concurrently_with_capacity_one(pool):
    jobs = [submit(pool), submit(pool, client=pool.two)]
    barrier = threading.Barrier(2)
    pool.first.barrier = pool.second.barrier = barrier
    with concurrent.futures.ThreadPoolExecutor(2) as workers:
        list(workers.map(pool.fleet.step, ['primary', 'second']))
    assert len(pool.first.jobs) == len(pool.second.jobs) == 1
    assert {row(pool, j['id'])['node_id'] for j in jobs} == {'primary', 'second'}
    assert all(row(pool, j['id'])['status'] == 'running' for j in jobs)
    third = submit(pool)
    pool.fleet.step('primary'); pool.fleet.step('second')
    assert row(pool, third['id'])['status'] == 'queued'
    assert pool.one.get('/accounts/me').json()['user']['credits'] == 1_000_000 - 20


def test_capabilities_health_and_remote_external_load_gate_dispatch(pool):
    body = PoolInput(nodes=[NodeInput(**n) for n in pool.fleet.nodes()])
    body.nodes[0].workflows = [REFERENCE_WORKFLOW]
    pool.fleet.save(body)
    text = submit(pool)
    pool.fleet.step('primary')
    assert row(pool, text['id'])['status'] == 'queued'
    pool.second.online = False
    pool.fleet.step('second')
    assert row(pool, text['id'])['status'] == 'queued'
    pool.second.online = True; pool.second.external_load = 1
    pool.fleet.health(pool.fleet.node('second'), force=True); pool.fleet.step('second')
    assert row(pool, text['id'])['status'] == 'queued'
    pool.second.external_load = 0
    pool.fleet.health(pool.fleet.node('second'), force=True); pool.fleet.step('second')
    assert row(pool, text['id'])['node_id'] == 'second'


def test_missing_installed_workflow_is_not_assumed_from_gpu_type(pool):
    pool.first.workflows = []
    job = submit(pool)
    pool.fleet.step('primary')
    assert row(pool, job['id'])['status'] == 'queued'
    assert pool.fleet.snapshot()['nodes'][0]['health']['available_workflows'] == []
    pool.fleet.step('second')
    assert row(pool, job['id'])['status'] == 'running'


def test_ambiguous_post_holds_only_its_node_and_never_replays(pool):
    pool.first.ambiguous = True
    uncertain, other = submit(pool), submit(pool, client=pool.two)
    pool.fleet.step('primary')
    assert row(pool, uncertain['id'])['status'] == 'review'
    pool.fleet.step('second'); pool.fleet.step('primary'); pool.fleet.step('second')
    assert row(pool, other['id'])['status'] == 'running'
    assert len(pool.first.jobs) == len(pool.second.jobs) == 1
    assert pool.one.get('/accounts/me').json()['user']['credits'] == 1_000_000 - 10


def test_drain_keeps_polling_and_routes_waiting_job_to_other_node(pool):
    first = submit(pool); pool.fleet.step('primary')
    body = PoolInput(nodes=[NodeInput(**n) for n in pool.fleet.nodes()]); body.nodes[0].draining = True
    pool.fleet.save(body)
    waiting = submit(pool)
    pool.first.done = True
    pool.fleet.step('primary'); pool.fleet.step('second')
    assert row(pool, first['id'])['status'] == 'done'
    assert row(pool, waiting['id'])['node_id'] == 'second'
    assert len(pool.first.jobs) == 1


def test_reference_uploads_go_to_selected_node_and_cache_is_per_node(pool):
    upload = pool.one.post('/accounts/upload', files={'file': ('ref.png', image_bytes())}).json()
    # Front-door submission remains available even when the original GPU is offline.
    pool.first.online = False
    linked = submit(pool, workflow=REFERENCE_WORKFLOW, images=[upload['url']])
    assert len(pool.first.uploads) == len(pool.second.uploads) == 0
    pool.fleet.step('second')
    assert row(pool, linked['id'])['status'] == 'running'
    assert pool.second.jobs[0]['input_values']['ref_image_0'] == 'two-ref-1.png'
    assert len(pool.first.uploads) == 0 and len(pool.second.uploads) == 1
    pool.fleet.upload_reference(pool.one.get('/accounts/me').json()['user']['id'], upload['url'], pool.fleet.node('second'))
    assert len(pool.second.uploads) == 1
    pool.first.online = True
    pool.fleet.upload_reference(pool.one.get('/accounts/me').json()['user']['id'], upload['url'], pool.fleet.node('primary'))
    assert len(pool.first.uploads) == 1
    forbidden = pool.two.post('/accounts/jobs', json={'workflow_id': REFERENCE_WORKFLOW, 'prompt': 'other', 'images': [upload['url']], 'idempotency_key': 'not-owned-reference'})
    assert forbidden.status_code in (403, 404)


def test_same_filename_media_download_and_export_read_the_recorded_gpu(pool):
    pool.fleet.user_concurrency = 2
    first, second = submit(pool), submit(pool)
    pool.fleet.step('primary'); pool.fleet.step('second')
    pool.first.done = pool.second.done = True
    pool.fleet.step('primary'); pool.fleet.step('second')
    results = [json.loads(row(pool, j['id'])['result'])['results'][0]['url'] for j in (first, second)]
    assert results[0] != results[1]
    assert pool.one.get(results[0].removeprefix('/studio-api')).content == pool.first.media
    assert pool.one.get(results[1].removeprefix('/studio-api')).content == pool.second.media
    assert pool.two.get(results[1].removeprefix('/studio-api')).status_code == 404
    pool.first.online = False
    assert pool.one.get(results[1].removeprefix('/studio-api')).content == pool.second.media
    from studio_accounts import CURRENT_USER
    token = CURRENT_USER.set(pool.accounts.rows('SELECT * FROM users WHERE id=?', (pool.one.get('/accounts/me').json()['user']['id'],))[0])
    try:
        with pool.studio.open_draft_media(results[1], 'ignored') as response:
            assert response.read() == pool.second.media
    finally:
        CURRENT_USER.reset(token)


def test_restart_requeues_only_preparation_and_holds_unknown_submission(pool):
    jobs = [submit(pool) for _ in range(3)]
    with pool.accounts.transaction() as db:
        for job, status in zip(jobs, ('preparing', 'submitting', 'running')):
            db.execute('UPDATE jobs SET status=?,node_id=?,prompt_id=? WHERE id=?', (status, 'second', 'same-source-prompt', job['id']))
    pool.fleet.recover()
    assert [row(pool, j['id'])['status'] for j in jobs] == ['queued', 'review', 'running']
    assert row(pool, jobs[0]['id'])['node_id'] is None
    assert row(pool, jobs[2]['id'])['node_id'] == 'second'


def test_persistent_poll_outage_holds_without_double_charge_or_migration(pool):
    job = submit(pool); pool.fleet.step('primary'); pool.first.online = False
    with pool.accounts.transaction() as db:
        db.execute('UPDATE jobs SET poll_failed_at=? WHERE id=?', (time.time() - 400, job['id']))
    pool.fleet.step('primary'); pool.fleet.step('second')
    assert row(pool, job['id'])['status'] == 'review'
    assert len(pool.first.jobs) == 1 and not pool.second.jobs
    assert pool.one.get('/accounts/me').json()['user']['credits'] == 1_000_000 - 10


def test_configuration_roles_key_masking_compatibility_and_node_identity(pool):
    assert pool.one.get('/software/gpu-nodes').status_code == 403
    duplicate = PoolInput(nodes=[NodeInput(**n) for n in pool.fleet.nodes()])
    duplicate.nodes[1].base_url = duplicate.nodes[0].base_url.replace('127.0.0.1', 'localhost')
    with pytest.raises(Exception) as error:pool.fleet.save(duplicate)
    assert getattr(error.value, 'status_code', None) == 422
    created = create_software_admin(pool.accounts, 'gpu-operator', 'long-private-password')
    client = TestClient(pool.studio.app)
    token, csrf = pool.accounts.new_session(created['id']); client.cookies.set(COOKIE, token); client.headers['X-LichTV-CSRF'] = csrf
    body = {'nodes': pool.fleet.nodes()}; body['nodes'][1]['api_key'] = 'private-node-token'
    assert client.put('/software/gpu-nodes', json=body).status_code == 200
    pool.second.key = 'private-node-token'
    data = client.post('/software/gpu-nodes/probe').json()
    assert data['nodes'][1]['health']['healthy']
    assert 'private-node-token' not in json.dumps(data) and data['nodes'][1]['api_key_configured']
    assert 'base_url' not in pool.one.get('/scheduler/status').text
    body['nodes'][1].pop('api_key')
    assert client.put('/software/gpu-nodes', json=body).status_code == 200
    assert pool.fleet.node('second')['api_key'] == 'private-node-token'
    job = submit(pool); pool.fleet.step('second')
    body['nodes'][1]['base_url'] = 'http://127.0.0.1:11111'
    assert client.put('/software/gpu-nodes', json=body).status_code == 409
    body['nodes'] = body['nodes'][:1]
    assert client.put('/software/gpu-nodes', json=body).status_code == 409
    assert client.get('/accounts/admin').status_code == 403
    assert row(pool, job['id'])['node_id'] == 'second'


def test_atomic_capacity_claim_and_single_scheduler_lock(pool):
    jobs = [submit(pool) for _ in range(4)]
    node = pool.fleet.node('primary')
    with concurrent.futures.ThreadPoolExecutor(4) as workers:
        claimed = list(workers.map(lambda j: pool.fleet.claim(node, row(pool, j['id'])), jobs))
    assert sum(claimed) == 1
    # Acquire the real lock without launching a background dispatcher.
    import fcntl
    lock = (pool.accounts.root / 'gpu-scheduler.lock').open('a')
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    second = Fleet(pool.runtime)
    try:
        with pytest.raises(RuntimeError, match='Only one'):
            second.start()
    finally:
        lock.close()


def test_normalized_load_prefers_idle_gpu_over_spare_slot_on_busy_gpu(pool):
    pool.fleet.user_concurrency = 2
    body = PoolInput(nodes=[NodeInput(**n) for n in pool.fleet.nodes()]); body.nodes[0].max_concurrency = 2
    pool.fleet.save(body)
    for node in pool.fleet.nodes():pool.fleet.health(node, force=True)
    first = submit(pool); pool.fleet.step('primary')
    second = submit(pool); pool.fleet.step('primary')
    assert row(pool, first['id'])['node_id'] == 'primary'
    assert row(pool, second['id'])['status'] == 'queued'
    pool.fleet.step('second')
    assert row(pool, second['id'])['node_id'] == 'second'


def test_recently_unserved_user_gets_turn_ahead_of_large_batch(pool):
    first = submit(pool); older_batch = submit(pool)
    pool.fleet.step('primary')
    later_user = submit(pool, client=pool.two)
    pool.first.done = True
    pool.fleet.step('primary')
    assert row(pool, first['id'])['status'] == 'done'
    assert row(pool, later_user['id'])['status'] == 'running'
    assert row(pool, older_batch['id'])['status'] == 'queued'


def test_cross_gpu_continuity_extracts_source_frame_and_uploads_to_target(pool):
    from test_studio_story import project_for
    _, project = project_for(pool.one)
    reference = next(p for p in pool.runtime.catalog if p['id'] == REFERENCE_WORKFLOW)
    reference['input_values']['ref_image_8'] = ''
    reference['workflow_template']['1']['inputs']['ref_image_8'] = ''
    reference['workflow_template']['_api_config']['enabledParams']['1:ref_image_8'] = True
    reference['workflow_template']['_api_config']['apiNames']['1:ref_image_8'] = 'ref_image_8'
    parent_node, child_node = project['nodes']
    parent = submit(pool, project_id=project['id'], scene_id=parent_node['id'])
    pool.fleet.step('primary')
    pool.first.media = (Path(__file__).resolve().parents[3] / 'assets/benchmarks/lichtv-2026-11-15/samples/home-u00.mp4').read_bytes()
    pool.first.done = True; pool.fleet.step('primary')
    assert pool.one.put(f"/production/projects/{project['id']}/shots/{child_node['id']}/continuity", json={'enabled': True, 'frame': 'last'}).status_code == 200
    child = submit(pool, workflow=REFERENCE_WORKFLOW, project_id=project['id'], scene_id=child_node['id'])
    pool.fleet.step('second')
    assert row(pool, child['id'])['node_id'] == 'second' and row(pool, child['id'])['status'] == 'running'
    assert pool.second.jobs[0]['input_values']['ref_image_8'].startswith('two-ref-')
    assert not pool.first.uploads
    assert '<Picture 9>' in pool.second.jobs[0]['input_values']['prompt']


def test_each_node_uses_its_own_private_workflow_graph(pool):
    import copy
    plans = copy.deepcopy(pool.runtime.catalog)
    for p in plans:
        graph = p['workflow_template']; graph['99'] = graph.pop('1')
        config = graph['_api_config']
        for key in ('enabledParams', 'apiNames', 'formValues'):
            config[key] = {name.replace('1:', '99:', 1): value for name, value in config[key].items()}
        if p.get('duration_key'):p['duration_key'] = p['duration_key'].replace('1:', '99:', 1)
    folder = pool.accounts.root / 'node-catalogs'; folder.mkdir()
    (folder / 'second.json').write_text(json.dumps(plans))
    body = PoolInput(nodes=[NodeInput(**n) for n in pool.fleet.nodes()]); body.nodes[1].catalog = 'second.json'
    pool.fleet.save(body)
    job = submit(pool); pool.fleet.step('second')
    assert row(pool, job['id'])['status'] == 'running'
    graph = pool.second.jobs[0]['workflow_template']
    assert '99' in graph and '1' not in graph and graph['99']['inputs']['seconds'] == 5
    # A changed API alias requires an explicit adapter, never silent misrouting.
    plans[0]['workflow_template']['_api_config']['apiNames']['99:prompt'] = 'different_prompt_contract'
    (folder / 'second.json').write_text(json.dumps(plans))
    with pytest.raises(Exception) as error:pool.fleet.save(body)
    assert getattr(error.value, 'status_code', None) == 422


def test_upgrade_preserves_existing_ledger_media_and_inflight_node(pool, tmp_path):
    from studio_accounts import Accounts, Runtime
    accounts = Accounts(tmp_path / 'legacy')
    user = accounts.register('legacy-user', 'long-password-123')
    before = []
    for i in range(2):
        before.append(accounts.create_job(user, {'workflow_id': TEXT_WORKFLOW, 'prompt': 'old', 'idempotency_key': 'legacy-job-'+str(i)}, {}, 5))
    with accounts.transaction() as db:
        db.execute("UPDATE jobs SET status='running',prompt_id='existing-gpu-prompt' WHERE id=?", (before[0]['id'],))
    media = accounts.media(user['id'], '/output/old.mp4', 'output', before[0]['id'])
    balance = accounts.rows('SELECT credits FROM users')[0]['credits']
    ledger = accounts.rows('SELECT * FROM ledger ORDER BY id')
    path = accounts.root / 'catalog.json'; path.write_text(json.dumps(pool.runtime.catalog))
    upgraded = Runtime(accounts, pool.first.url, path)
    existing = accounts.rows('SELECT * FROM jobs WHERE id=?', (before[0]['id'],))[0]
    assert existing['node_id'] == 'primary' and existing['status'] == 'running' and existing['prompt_id'] == 'existing-gpu-prompt'
    assert accounts.rows('SELECT node_id FROM jobs WHERE id=?', (before[1]['id'],))[0]['node_id'] is None
    assert accounts.rows('SELECT credits FROM users')[0]['credits'] == balance
    assert accounts.rows('SELECT * FROM ledger ORDER BY id') == ledger
    assert accounts.rows('SELECT * FROM media WHERE id=?', (media['id'],))[0] == media
    with upgraded.open_media(media) as response:assert response.read() == pool.first.media


def test_hidden_load_image_reference_is_copied_to_target_gpu(pool):
    identifier = 'API-B18-Qwenimage2.1'
    image_plan = next(p for p in pool.runtime.catalog if p['id'] == identifier)
    for key in ('ref_image_0', 'ref_image_1', 'ref_image_2'):
        image_plan['input_values'].pop(key)
        image_plan['workflow_template']['1']['inputs'].pop(key)
        image_plan['workflow_template']['_api_config']['enabledParams'].pop('1:' + key)
        image_plan['workflow_template']['_api_config']['apiNames'].pop('1:' + key)
    image_plan['reference_required'] = True
    image_plan['image_slots'] = ['4:image']
    image_plan['workflow_template']['4'] = {'class_type': 'LoadImage', 'inputs': {'image': ''}}
    upload = pool.one.post('/accounts/upload', files={'file': ('hidden.png', image_bytes())}).json()
    job = submit(pool, workflow=identifier, images=[upload['url']])
    assert job['cost'] == 0
    pool.fleet.step('second')
    assert row(pool, job['id'])['status'] == 'running'
    assert pool.second.jobs[0]['workflow_template']['4']['inputs']['image'] == 'two-ref-1.png'
    assert not pool.first.uploads and len(pool.second.uploads) == 1


def test_user_concurrency_limit_keeps_second_job_queued_and_reports_rank(pool):
    first = submit(pool)
    pool.fleet.step('primary')
    second = submit(pool)
    pool.fleet.step('second')
    assert row(pool, first['id'])['status'] == 'running'
    assert row(pool, second['id'])['status'] == 'queued'
    jobs = pool.one.get('/accounts/jobs').json()
    assert jobs['user_concurrency'] == 1
    assert next(job for job in jobs['items'] if job['id'] == second['id'])['queue_position'] == 1
    independent = submit(pool, client=pool.two)
    pool.fleet.step('second')
    assert row(pool, independent['id'])['status'] == 'running'
