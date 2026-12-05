"""Durable partner state sharing the Studio database transaction boundary."""
import base64
import hashlib
import hmac
import json
import math
import secrets
import time
from datetime import datetime, timezone

ERRORS = {
    'UNAUTHORIZED': (401, '密钥缺失、无效或已撤销'),
    'FORBIDDEN_WORKFLOW': (403, '密钥未开通该工作流'),
    'QUOTA_EXCEEDED': (403, '当期额度已用尽'),
    'NOT_FOUND': (404, '素材或任务不存在'),
    'ASSET_EXPIRED': (410, '素材已过期，请重新上传'),
    'IDEMPOTENCY_CONFLICT': (409, '此幂等键已用于不同请求'),
    'JOB_NOT_CANCELABLE': (409, '任务当前无法取消'),
    'INVALID_ARGUMENT': (422, '请求参数无效'),
    'REFERENCE_REQUIRED': (422, '该工作流需要参考图'),
    'REFERENCE_COUNT_INVALID': (422, '参考图数量超出允许范围'),
    'UNSUPPORTED_ENUM': (422, '参数不在允许值范围内'),
    'ASSET_TYPE_UNSUPPORTED': (422, '仅接受有效的 JPG、PNG 或 WebP 图片'),
    'PAYLOAD_TOO_LARGE': (413, '请求体或素材大小超限'),
    'RATE_LIMITED': (429, '请求速率或在途任务数已达上限'),
    'UPSTREAM_UNAVAILABLE': (503, '生成服务暂不可用，请稍后重试'),
    'GENERATION_FAILED': (200, '生成未完成，请检查输入后重新提交'),
    'UPSTREAM_TIMEOUT': (200, '任务超过工作流时限'),
    'CONTENT_REJECTED': (422, '内容未通过检查，请修改后重试'),
}


class PartnerError(Exception):
    def __init__(self, code, field=None, reason=None, retry=None):
        self.code = code
        self.status, self.message = ERRORS[code]
        self.details = [{'field': field, 'reason': reason}] if field else []
        self.retry = retry
        super().__init__(self.message)


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def timestamp(value):
    return datetime.fromtimestamp(value, timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ') if value is not None else None


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def token(prefix):
    return prefix + '_' + secrets.token_hex(16)


def mac(key, data):
    return hmac.new(key, data.encode(), hashlib.sha256).hexdigest()


def cursor_encode(row, secret):
    data = encoded([row['created_at'], row['id']])
    return base64.urlsafe_b64encode(data.encode()).decode().rstrip('=') + '.' + mac(secret, data)


def cursor_decode(value, secret):
    try:
        b64, sign = value.split('.', 1)
        data = base64.urlsafe_b64decode(b64 + '=' * (-len(b64) % 4)).decode()
        if not hmac.compare_digest(mac(secret, data), sign):
            raise ValueError()
        date, identifier = json.loads(data)
        if not isinstance(date, (int, float)) or not math.isfinite(date) or not isinstance(identifier, str):
            raise ValueError()
        return date, identifier
    except (ValueError, TypeError):
        raise PartnerError('INVALID_ARGUMENT', 'cursor', '游标无效') from None


SCHEMA = '''
CREATE TABLE IF NOT EXISTS partner_tenants(
    id TEXT PRIMARY KEY, owner_id TEXT UNIQUE NOT NULL REFERENCES users(id), name TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active', quota_monthly INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS partner_keys(
    id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL REFERENCES partner_tenants(id),
    prefix TEXT NOT NULL, secret_hash TEXT UNIQUE NOT NULL, environment TEXT NOT NULL,
    workflows TEXT NOT NULL, revoked_at REAL, created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS partner_callbacks(
    tenant_id TEXT NOT NULL REFERENCES partner_tenants(id), url TEXT NOT NULL,
    PRIMARY KEY(tenant_id,url)
);
CREATE TABLE IF NOT EXISTS partner_assets(
    id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL REFERENCES partner_tenants(id), canvas_id TEXT NOT NULL,
    purpose TEXT NOT NULL, mime_type TEXT NOT NULL, size_bytes INTEGER NOT NULL, width INTEGER NOT NULL,
    height INTEGER NOT NULL, sha256 TEXT NOT NULL, created_at REAL NOT NULL, expires_at REAL NOT NULL,
    deleted_at REAL
);
CREATE INDEX IF NOT EXISTS partner_assets_expiry ON partner_assets(expires_at);
CREATE TABLE IF NOT EXISTS partner_jobs(
    id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL REFERENCES partner_tenants(id),
    workflow_type TEXT NOT NULL, status TEXT NOT NULL, request TEXT NOT NULL, plan TEXT NOT NULL,
    credits INTEGER NOT NULL, quota_period TEXT NOT NULL, created_at REAL NOT NULL,
    started_at REAL, finished_at REAL, due REAL NOT NULL, lease_until REAL,
    lease TEXT, upstream_id TEXT, cancel_requested INTEGER NOT NULL DEFAULT 0,
    progress INTEGER NOT NULL DEFAULT 0, attempts INTEGER NOT NULL DEFAULT 0,
    publish_attempts INTEGER NOT NULL DEFAULT 0, result TEXT, error TEXT, request_id TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS partner_jobs_due ON partner_jobs(status,due);
CREATE INDEX IF NOT EXISTS partner_jobs_owner ON partner_jobs(tenant_id,created_at DESC,id DESC);
CREATE INDEX IF NOT EXISTS partner_jobs_quota ON partner_jobs(tenant_id,quota_period,status);
CREATE TABLE IF NOT EXISTS partner_events(
    id INTEGER PRIMARY KEY, task_id TEXT NOT NULL REFERENCES partner_jobs(id) ON DELETE CASCADE,
    before_status TEXT, after_status TEXT NOT NULL, created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS partner_idempotency(
    tenant_id TEXT NOT NULL, idem TEXT NOT NULL, fingerprint TEXT NOT NULL,
    task_id TEXT NOT NULL REFERENCES partner_jobs(id) ON DELETE CASCADE,
    expires_at REAL NOT NULL, PRIMARY KEY(tenant_id,idem)
);
CREATE TABLE IF NOT EXISTS partner_prices(
    workflow_type TEXT NOT NULL, duration INTEGER NOT NULL, resolution TEXT NOT NULL,
    credits INTEGER NOT NULL CHECK(credits>=0), effective_at REAL NOT NULL,
    PRIMARY KEY(workflow_type,duration,resolution,effective_at)
);
CREATE TABLE IF NOT EXISTS partner_ledger(
    task_id TEXT NOT NULL REFERENCES partner_jobs(id) ON DELETE CASCADE, kind TEXT NOT NULL,
    credits INTEGER NOT NULL, created_at REAL NOT NULL, PRIMARY KEY(task_id,kind)
);
CREATE TABLE IF NOT EXISTS partner_limits(
    tenant_id TEXT NOT NULL, bucket TEXT NOT NULL, available REAL NOT NULL, updated_at REAL NOT NULL,
    PRIMARY KEY(tenant_id,bucket)
);
CREATE TABLE IF NOT EXISTS partner_deliveries(
    id TEXT PRIMARY KEY, task_id TEXT UNIQUE NOT NULL REFERENCES partner_jobs(id) ON DELETE CASCADE,
    event_id TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL DEFAULT 'pending',
    due REAL NOT NULL, claim TEXT, lease_until REAL, last_error TEXT
);
CREATE INDEX IF NOT EXISTS partner_deliveries_due ON partner_deliveries(status,due);
CREATE TABLE IF NOT EXISTS partner_audit(
    id INTEGER PRIMARY KEY, tenant_id TEXT, action TEXT NOT NULL, request_id TEXT,
    created_at REAL NOT NULL
);
'''


def audit(db, tenant, action, request_id=None):
    db.execute('INSERT INTO partner_audit(tenant_id,action,request_id,created_at) VALUES(?,?,?,?)',
               (tenant, action, request_id, time.time()))


def quota(db, tenant, now):
    period = datetime.fromtimestamp(now, timezone.utc).strftime('%Y-%m')
    used = db.execute("""SELECT count(*) FROM partner_jobs WHERE tenant_id=? AND quota_period=?
                         AND status IN ('queued','running','succeeded')""", (tenant['id'], period)).fetchone()[0]
    return period, max(0, tenant['quota_monthly']-used) if tenant['quota_monthly'] else None


def authenticate(accounts, raw, environment):
    if not raw or not raw.startswith(f'Bearer lct_{environment}_') or len(raw)>160:
        raise PartnerError('UNAUTHORIZED')
    matches = accounts.rows('''SELECT t.*,k.workflows FROM partner_keys k JOIN partner_tenants t ON t.id=k.tenant_id
                               JOIN users u ON t.owner_id=u.id WHERE k.secret_hash=? AND k.environment=?
                               AND k.revoked_at IS NULL AND t.status='active' AND u.status='active' ''',
                            (digest(raw[7:]), environment))
    if not matches:
        raise PartnerError('UNAUTHORIZED')
    return matches[0]


def rate_limit(accounts, tenant, bucket, rate, headers):
    now = time.time()
    capacity = rate*2
    with accounts.transaction() as db:
        previous = db.execute('SELECT available,updated_at FROM partner_limits WHERE tenant_id=? AND bucket=?',
                              (tenant['id'], bucket)).fetchone()
        available = min(capacity, previous[0]+max(0, now-previous[1])*rate) if previous else capacity
        allowed = available>=1
        remaining = available-int(allowed)
        db.execute('INSERT OR REPLACE INTO partner_limits VALUES(?,?,?,?)', (tenant['id'],bucket,remaining,now))
        _, quota_remaining = quota(db, tenant, now)
    headers.update({
        'X-RateLimit-Limit': str(capacity), 'X-RateLimit-Remaining': str(int(remaining)),
        'X-RateLimit-Reset': str(math.ceil(now+(capacity-remaining)/rate)),
        'X-Quota-Remaining': str(quota_remaining) if quota_remaining is not None else 'unlimited',
    })
    if not allowed:
        raise PartnerError('RATE_LIMITED', retry=max(1, math.ceil((1-remaining)/rate)))


def ledger(db, job, kind, now):
    db.execute('INSERT INTO partner_ledger VALUES(?,?,?,?)', (job['id'],kind,job['credits'],now))


def event(db, job_id, before, after, now):
    db.execute('INSERT INTO partner_events(task_id,before_status,after_status,created_at) VALUES(?,?,?,?)',
               (job_id,before,after,now))


def finish(db, job, status, now, *, result=None, error=None):
    changed=db.execute("""UPDATE partner_jobs SET status=?,finished_at=?,result=?,error=?,progress=?,
                         lease=NULL,lease_until=NULL WHERE id=? AND status=? AND lease IS ?""",
                       (status, now, encoded(result) if result is not None else None,
                        encoded(error) if error is not None else None, 100 if status=='succeeded' else job['progress'],
                        job['id'],job['status'],job['lease'])).rowcount
    if not changed:
        return False
    event(db,job['id'],job['status'],status,now)
    ledger(db,job,'settle' if status=='succeeded' else 'release',now)
    if json.loads(job['request']).get('callback_url'):
        db.execute('INSERT INTO partner_deliveries(id,task_id,event_id,due) VALUES(?,?,?,?)',
                   (token('dlv'),job['id'],token('evt'),now))
    return True
