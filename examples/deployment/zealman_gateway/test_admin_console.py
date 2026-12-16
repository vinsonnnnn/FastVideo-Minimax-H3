"""CPU-only tests for the admin console: member overview, credit config, password reset, and job freeze controls."""
import json
from pathlib import Path
import sys
import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).parent))
import studio_accounts as module
import studio_gpu_pool as gpu_pool


def template():
    return {
        'id': 'safe-h3',
        'category': 'H3视频',
        'duration_key': '1:seconds',
        'input_values': {'seconds': 5, 'prompt': '', 'ref_image_0': None},
        'workflow_template': {
            '1': {'class_type': 'Pick', 'inputs': {'seconds': 5, 'prompt': '', 'ref_image_0': None}},
            '_api_config': {
                'enabledParams': {'1:seconds': True, '1:prompt': True, '1:ref_image_0': True},
                'apiNames': {'1:seconds': 'seconds', '1:prompt': 'prompt', '1:ref_image_0': 'ref_image_0'},
                'formValues': {},
            },
        },
    }


def job_body(key):
    return {'workflow_id': 'safe-h3', 'idempotency_key': key, 'prompt': 'A cinematic dolly shot', 'seconds': 5}


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(module, 'password_hash', lambda password: 'test:' + password)
    monkeypatch.setattr(module, 'password_valid', lambda password, stored: stored == 'test:' + password)
    catalog = tmp_path / 'catalog.json'
    catalog.write_text(json.dumps([template()]))
    app = FastAPI()
    accounts = module.install(app, tmp_path, 'http://unused', catalog, start_worker=False)
    accounts.register('super_admin', 'admin-password-123', admin=True)

    admin_client = TestClient(app)
    res = admin_client.post('/accounts/login', json={'username': 'super_admin', 'password': 'admin-password-123'})
    assert res.status_code == 200
    admin_client.headers['X-LichTV-CSRF'] = res.json()['csrf']

    member_client = TestClient(app)
    res = member_client.post('/accounts/register', json={'username': 'alice_member', 'password': 'member-password-123'})
    assert res.status_code == 200
    member_client.headers['X-LichTV-CSRF'] = res.json()['csrf']
    member_id = res.json()['user']['id']

    return admin_client, member_client, member_id, accounts, app


def test_admin_set_exact_credits_and_idempotency(env):
    admin_client, member_client, member_id, accounts, _ = env
    assert member_client.get('/accounts/me').json()['user']['credits'] == 1000

    # Set exact credits UP (1000 -> 50000)
    r1 = admin_client.post(
        f'/accounts/admin/users/{member_id}/credits/set',
        json={'target_credits': 50000, 'reason': '升级测试额度', 'idempotency_key': 'set-key-0001'},
    )
    assert r1.status_code == 200
    assert r1.json()['credits'] == 50000
    assert r1.json()['delta'] == 49000
    assert member_client.get('/accounts/me').json()['user']['credits'] == 50000

    # Replay same idempotency_key is a safe no-op
    r1_dup = admin_client.post(
        f'/accounts/admin/users/{member_id}/credits/set',
        json={'target_credits': 50000, 'reason': '升级测试额度', 'idempotency_key': 'set-key-0001'},
    )
    assert r1_dup.status_code == 200
    assert member_client.get('/accounts/me').json()['user']['credits'] == 50000

    # Set exact credits DOWN (50000 -> 250)
    r2 = admin_client.post(
        f'/accounts/admin/users/{member_id}/credits/set',
        json={'target_credits': 250, 'reason': '回收多余测试积分', 'idempotency_key': 'set-key-0002'},
    )
    assert r2.status_code == 200
    assert r2.json()['credits'] == 250
    assert r2.json()['delta'] == -49750
    assert member_client.get('/accounts/me').json()['user']['credits'] == 250

    # Set exact credits to 0
    r3 = admin_client.post(
        f'/accounts/admin/users/{member_id}/credits/set',
        json={'target_credits': 0, 'reason': '清零额度', 'idempotency_key': 'set-key-0003'},
    )
    assert r3.status_code == 200
    assert member_client.get('/accounts/me').json()['user']['credits'] == 0
    remaining_lots = accounts.rows(
        'SELECT coalesce(sum(remaining), 0) AS total FROM credit_lots WHERE user_id=? AND expired=0', (member_id,)
    )[0]['total']
    assert remaining_lots == 0

    # Non-admin member cannot configure credits
    forbidden = member_client.post(
        f'/accounts/admin/users/{member_id}/credits/set',
        json={'target_credits': 99999, 'reason': 'self grant', 'idempotency_key': 'self-key-0001'},
    )
    assert forbidden.status_code == 403


def test_admin_reset_password_revokes_sessions(env):
    admin_client, member_client, member_id, _, app = env

    # Member cannot reset passwords
    assert member_client.post(
        f'/accounts/admin/users/{member_id}/password',
        json={'new_password': 'hacked-password-999'},
    ).status_code == 403

    # Admin resets member password
    res = admin_client.post(
        f'/accounts/admin/users/{member_id}/password',
        json={'new_password': 'new-secure-pass-2026'},
    )
    assert res.status_code == 200
    assert res.json()['username'] == 'alice_member'

    # Old member session is immediately revoked
    assert member_client.get('/accounts/me').status_code == 401

    # Old password fails, new password succeeds
    fresh = TestClient(app)
    assert fresh.post('/accounts/login', json={'username': 'alice_member', 'password': 'member-password-123'}).status_code == 401
    ok = fresh.post('/accounts/login', json={'username': 'alice_member', 'password': 'new-secure-pass-2026'})
    assert ok.status_code == 200
    assert ok.json()['user']['username'] == 'alice_member'


def test_admin_job_overview_freeze_unfreeze_and_cancel(env):
    admin_client, member_client, member_id, accounts, _ = env

    # Member submits 2 jobs (cost 10 each, remaining 980)
    j1 = member_client.post('/accounts/jobs', json=job_body('job-freeze-1')).json()
    j2 = member_client.post('/accounts/jobs', json=job_body('job-freeze-2')).json()
    assert member_client.get('/accounts/me').json()['user']['credits'] == 980

    # Dashboard shows KPIs, per-user job stats, and active_jobs
    dash = admin_client.get('/accounts/admin').json()
    assert dash['summary']['total_users'] == 2
    assert dash['summary']['queued_jobs'] == 2
    assert dash['summary']['frozen_jobs'] == 0
    assert len(dash['active_jobs']) == 2
    alice_row = next(u for u in dash['users'] if u['id'] == member_id)
    assert alice_row['jobs']['queued'] == 2 and alice_row['jobs']['total'] == 2

    # Admin lists jobs for alice_member
    user_jobs = admin_client.get(f'/accounts/admin/users/{member_id}/jobs').json()
    assert user_jobs['user']['username'] == 'alice_member'
    assert len(user_jobs['items']) == 2

    # Non-admin cannot freeze jobs
    assert member_client.post(f"/accounts/admin/jobs/{j1['id']}/freeze", json={'reason': 'no'}).status_code == 403

    # Admin freezes job 1
    f1 = admin_client.post(f"/accounts/admin/jobs/{j1['id']}/freeze", json={'reason': '人工审核暂停'})
    assert f1.status_code == 200 and f1.json()['status'] == 'frozen'

    # GPU dispatcher QUEUE_ORDER must skip frozen job 1 and only return job 2
    dispatchable = [row['id'] for row in accounts.rows(gpu_pool.QUEUE_ORDER, (time.time(),))]
    assert j1['id'] not in dispatchable
    assert j2['id'] in dispatchable

    # Member cannot self-cancel a frozen job
    assert member_client.post(f"/accounts/jobs/{j1['id']}/cancel", json={}).status_code == 409

    # Admin dashboard reflects 1 queued + 1 frozen
    dash2 = admin_client.get('/accounts/admin').json()
    assert dash2['summary']['queued_jobs'] == 1
    assert dash2['summary']['frozen_jobs'] == 1

    # Admin unfreezes job 1 -> back in QUEUE_ORDER
    u1 = admin_client.post(f"/accounts/admin/jobs/{j1['id']}/unfreeze", json={})
    assert u1.status_code == 200 and u1.json()['status'] == 'queued'
    dispatchable2 = [row['id'] for row in accounts.rows(gpu_pool.QUEUE_ORDER, (time.time(),))]
    assert j1['id'] in dispatchable2 and j2['id'] in dispatchable2

    # Simulate j2 already running on GPU, then bulk freeze user's jobs
    with accounts.transaction() as db:
        db.execute("UPDATE jobs SET status='running', node_id='primary' WHERE id=?", (j2['id'],))
    bulk_freeze = admin_client.post(f'/accounts/admin/users/{member_id}/jobs/freeze', json={'reason': '批量冻结排查'})
    assert bulk_freeze.status_code == 200
    assert bulk_freeze.json()['frozen'] == 1
    assert bulk_freeze.json()['stopping'] == 1
    j2_row = accounts.rows('SELECT status, cancel_requested FROM jobs WHERE id=?', (j2['id'],))[0]
    assert j2_row['status'] == 'running' and j2_row['cancel_requested'] is not None

    # Admin force-cancels frozen job 1 -> immediate refund of 10 credits
    c1 = admin_client.post(f"/accounts/admin/jobs/{j1['id']}/cancel", json={})
    assert c1.status_code == 200 and c1.json()['released'] is True
    assert member_client.get('/accounts/me').json()['user']['credits'] == 990

    # Bulk unfreeze when 0 frozen jobs left returns unfrozen=0 cleanly
    bulk_unfreeze = admin_client.post(f'/accounts/admin/users/{member_id}/jobs/unfreeze', json={})
    assert bulk_unfreeze.status_code == 200 and bulk_unfreeze.json()['unfrozen'] == 0
