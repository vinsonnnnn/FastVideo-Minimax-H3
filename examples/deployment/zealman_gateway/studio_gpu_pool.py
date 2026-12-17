"""Durable GPU node routing for compatible ComfyUI panel API backends.

One control process; independent bounded node workers. A submitted or uncertain
job never moves to another GPU automatically. Node secrets stay server-side.
"""
import concurrent.futures
from statistics import median
import copy
import fcntl
import hashlib
import io
import json
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from fastapi import HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

ACTIVE = ('preparing', 'submitting', 'running', 'review')
HEALTH_DISPLAY_TTL = 15


class NodeInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: str = Field(pattern=r'^[a-z0-9][a-z0-9_-]{0,47}$')
    name: str = Field(min_length=1, max_length=100)
    gpu: str = Field(default='', max_length=100)
    adapter: str = Field(default='comfy-panel-v1', pattern=r'^comfy-panel-v1$')
    base_url: str = Field(min_length=1, max_length=500)
    enabled: bool = False
    draining: bool = False
    max_concurrency: int = Field(default=1, ge=1, le=8)
    workflows: list[str] = Field(default_factory=list, max_length=200)
    catalog: str | None = Field(default=None, pattern=r'^[a-zA-Z0-9_-]+\.json$')
    api_key: str | None = Field(default=None, max_length=2000)
    clear_api_key: bool = False
    verify_workflows: bool = True
    poll_failure_seconds: int = Field(default=300, ge=60, le=86400)
    max_job_seconds: int = Field(default=7200, ge=60, le=86400)


class PoolInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    nodes: list[NodeInput] = Field(min_length=1, max_length=32)


def atomic_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + '.' + secrets.token_hex(6) + '.tmp')
    try:
        with temporary.open('x') as stream:
            temporary.chmod(0o600)
            json.dump(data, stream, ensure_ascii=False, indent=2)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


ACTIVE_STATUSES = "('preparing','submitting','running','review')"
AFFINITY_MAX_WAIT_SECONDS = 180
AFFINITY_MAX_STREAK = 3
QUEUE_ORDER = """SELECT j.* FROM jobs j JOIN users u ON u.id=j.user_id
    WHERE j.status='queued' AND j.retry_after<=? AND u.status='active'
    ORDER BY (SELECT max(e.created_at) FROM gpu_dispatch_events e JOIN jobs x ON x.id=e.job_id
              WHERE x.user_id=j.user_id AND e.event='claimed') NULLS FIRST,j.created_at,j.id LIMIT 500"""


class Fleet:
    def __init__(self, runtime):
        self.runtime, self.accounts = runtime, runtime.accounts
        self.config_path = self.accounts.root / 'gpu-nodes.json'
        self.config_lock = threading.RLock()
        self.node_locks = {}
        self.last_workflow = {}
        self.affinity_streak = {}
        self.process_lock = None
        self.user_concurrency = 1
        with self.accounts.transaction() as db:
            columns = {r['name'] for r in db.execute('PRAGMA table_info(jobs)')}
            for name, kind in [('node_id', 'TEXT'), ('dispatch_payload', 'TEXT'),
                               ('wait_reason', 'TEXT'), ('retry_after', 'REAL NOT NULL DEFAULT 0'),
                               ('submitted_at', 'REAL'), ('poll_failed_at', 'REAL'), ('progress', 'REAL')]:
                if name not in columns:
                    db.execute('ALTER TABLE jobs ADD COLUMN ' + name + ' ' + kind)
            # Existing in-flight jobs must stay on the original server.
            db.execute("UPDATE jobs SET node_id='primary' WHERE node_id IS NULL AND status NOT IN ('queued','frozen')")
            db.executescript('''
                CREATE TABLE IF NOT EXISTS gpu_node_health(
                    node_id TEXT PRIMARY KEY,payload TEXT NOT NULL,updated_at REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS gpu_uploads(
                    node_id TEXT NOT NULL,asset_id TEXT NOT NULL,input_name TEXT NOT NULL,
                    PRIMARY KEY(node_id,asset_id));
                CREATE TABLE IF NOT EXISTS gpu_artifacts(
                    media_id TEXT PRIMARY KEY,node_id TEXT NOT NULL,remote_path TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS gpu_dispatch_events(
                    id INTEGER PRIMARY KEY,job_id TEXT NOT NULL,node_id TEXT NOT NULL,
                    event TEXT NOT NULL,created_at REAL NOT NULL);
                CREATE INDEX IF NOT EXISTS jobs_gpu_node ON jobs(node_id,status);
            ''')

    @property
    def configured(self):
        return self.config_path.exists()

    def nodes(self):
        with self.config_lock:
            if not self.configured:
                return [dict(id='primary', name='5090 · 主节点', gpu='RTX 5090',
                             base_url=self.runtime.panel, enabled=True, draining=False,
                             max_concurrency=1, workflows=[p['id'] for p in self.runtime.catalog],
                             adapter='comfy-panel-v1', catalog=None, api_key='',
                             verify_workflows=False, poll_failure_seconds=300, max_job_seconds=7200)]
            try:
                return [n.model_dump(exclude={'clear_api_key'}) for n in
                        PoolInput.model_validate(json.loads(self.config_path.read_text())).nodes]
            except Exception:
                # Never silently route to an old default after invalid configuration.
                raise HTTPException(503, 'GPU节点配置无效，请管理员检查私有配置文件') from None

    def node(self, identifier):
        node = next((n for n in self.nodes() if n['id'] == identifier), None)
        if not node:
            raise HTTPException(503, '产出来源GPU节点尚未配置，请管理员恢复该节点')
        return node

    def catalog(self, node):
        if not node.get('catalog'):
            return self.runtime.catalog
        path = self.accounts.root / 'node-catalogs' / node['catalog']
        try:
            return json.loads(path.read_text())
        except (OSError, ValueError):
            raise HTTPException(422, '节点私有工作流预设文件不可读') from None

    @staticmethod
    def aliases(plan):
        config = plan['workflow_template']['_api_config']
        return {config.get('apiNames', {}).get(k, k.rsplit(':', 1)[1])
                for k, on in config['enabledParams'].items() if on}

    def validate(self, body):
        old = {n['id']: n for n in self.nodes()}
        ids = [n.id for n in body.nodes]
        if len(ids) != len(set(ids)) or 'primary' not in ids:
            raise HTTPException(422, '节点ID不可重复，须保留primary节点以读取历史素材')
        for identifier, previous in old.items():
            if identifier not in ids:
                raise HTTPException(409, '已登记节点请停用保留，不能删除或复用ID')
        result = []
        endpoints = set()
        canonical = {p['id']: p for p in self.runtime.catalog}
        for item in body.nodes:
            node = item.model_dump(exclude={'clear_api_key'})
            try:
                parsed = urllib.parse.urlsplit(item.base_url)
                port = parsed.port or (443 if parsed.scheme == 'https' else 80)
            except ValueError:
                raise HTTPException(422, 'GPU节点API地址或端口格式不正确') from None
            if (parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username
                    or parsed.password or parsed.query or parsed.fragment
                    or parsed.scheme == 'http' and parsed.hostname not in ('127.0.0.1', '::1', 'localhost')):
                raise HTTPException(422, '节点API须使用HTTPS或SSH隧道的本机HTTP地址，不能包含账号或查询参数')
            host = 'loopback' if parsed.hostname in ('127.0.0.1', '::1', 'localhost') else parsed.hostname
            endpoint = (parsed.scheme, host, port, parsed.path.rstrip('/'))
            if endpoint in endpoints:
                raise HTTPException(422, '每个GPU节点须使用独立API地址，不能将同一推理进程重复登记')
            endpoints.add(endpoint)
            node['base_url'] = item.base_url.rstrip('/')
            previous = old.get(item.id, {})
            # Stable node IDs also identify the remote storage volume.
            if item.id in old and previous.get('base_url') != node['base_url']:
                raise HTTPException(409, '已登记节点地址不可替换为新实例；请新建节点ID，旧节点停用保留')
            node['api_key'] = '' if item.clear_api_key else item.api_key if item.api_key is not None else previous.get('api_key', '')
            if set(item.workflows) - canonical.keys():
                raise HTTPException(422, '节点包含未注册的工作流ID')
            plans = {p['id']: p for p in self.catalog(node)}
            for identifier in item.workflows:
                if identifier not in plans or self.aliases(plans[identifier]) != self.aliases(canonical[identifier]):
                    raise HTTPException(422, '节点工作流缺失或API参数合同不同，需要先适配私有预设')
                if bool(plans[identifier].get('duration_key')) != bool(canonical[identifier].get('duration_key')):
                    raise HTTPException(422, '节点工作流的视频计费类型不一致')
                if bool(plans[identifier].get('reference_required')) != bool(canonical[identifier].get('reference_required')):
                    raise HTTPException(422, '节点工作流的参考图要求与网站合同不一致')
            result.append(node)
        return result

    def save(self, body, actor=None):
        with self.config_lock:
            nodes = self.validate(body)
            atomic_json(self.config_path, {'nodes': nodes})
            with self.accounts.transaction() as db:
                # A changed capability or switch must get a fresh health check.
                db.execute('DELETE FROM gpu_node_health')
                if actor:
                    db.execute('INSERT INTO software_audit(user_id,action,created_at) VALUES(?,?,?)',
                               (actor['id'], '更新GPU节点配置（不记录地址或密钥）', time.time()))
        self.runtime.wake.set()

    def request(self, node, path, payload=None, timeout=10, headers=None, raw=False):
        # Preserve the legacy injectable transport for the original node/tests.
        if node['id'] == 'primary' and not node.get('api_key') and not raw and headers is None:
            return self.runtime.upstream(path, payload, timeout=timeout)
        head = dict(headers or {})
        if node.get('api_key'):
            head['Authorization'] = 'Bearer ' + node['api_key']
        if payload is not None:
            head['Content-Type'] = 'application/json'
        request = urllib.request.Request(node['base_url'] + path,
                    data=json.dumps(payload).encode() if payload is not None else None, headers=head)
        response = urllib.request.urlopen(request, timeout=timeout)
        if raw:
            return response
        with response:
            return json.load(response)

    def health(self, node, force=False):
        rows = self.accounts.rows('SELECT * FROM gpu_node_health WHERE node_id=?', (node['id'],))
        previous = json.loads(rows[0]['payload']) if rows else {}
        if not force and previous.get('next_probe', 0) > time.time():
            return previous
        stamp = time.time()
        value = dict(healthy=False, state='disabled', remote_load=0, available_workflows=[],
                     failures=previous.get('failures', 0), checked_at=stamp, next_probe=stamp + 5,
                     last_assigned_at=previous.get('last_assigned_at', 0))
        if node['enabled']:
            try:
                status = self.request(node, '/api/comfy/status', timeout=3)
                if status.get('running') is not True:
                    raise RuntimeError('ComfyUI is not ready')
                queue = self.request(node, '/api/comfy/proxy/queue', timeout=3)
                if not isinstance(queue.get('queue_running'), list) or not isinstance(queue.get('queue_pending'), list):
                    raise RuntimeError('Invalid queue protocol')
                allowed = list(node['workflows'])
                if node.get('verify_workflows', True):
                    listing = self.request(node, '/api/workflow/list', timeout=5)
                    installed = {w['id'] for w in listing['workflows']}
                    plans = {p['id']: p for p in self.catalog(node)}
                    allowed = [identifier for identifier in allowed if identifier in installed
                               or plans[identifier].get('submit_workflow_id') in installed]
                value.update(healthy=True, state='draining' if node['draining'] else 'healthy',
                             remote_load=len(queue['queue_running']) + len(queue['queue_pending']),
                             available_workflows=allowed, failures=0)
            except Exception:
                value.update(state='offline', failures=value['failures'] + 1,
                             error='节点健康检查失败，请检查API、隧道与ComfyUI服务')
                value['next_probe'] = stamp + min(60, 3 * 2 ** min(value['failures'], 4))
        with self.accounts.transaction() as db:
            db.execute('INSERT OR REPLACE INTO gpu_node_health VALUES(?,?,?)',
                       (node['id'], json.dumps(value), stamp))
        return value

    def active(self, node_id):
        return self.accounts.rows("SELECT * FROM jobs WHERE node_id=? AND status IN ('preparing','submitting','running','review') ORDER BY created_at", (node_id,))

    def snapshot(self, private=False):
        nodes = []
        for node in self.nodes():
            rows = self.accounts.rows('SELECT payload FROM gpu_node_health WHERE node_id=?', (node['id'],))
            health = json.loads(rows[0]['payload']) if rows else {'state': 'unchecked', 'healthy': False}
            fresh=time.time()-health.get('checked_at',0)<=HEALTH_DISPLAY_TTL
            if health.get('healthy') and not fresh:
                health={**health,'healthy':False,'state':'unchecked'}
            active = self.active(node['id'])
            item = {k: node[k] for k in ('id', 'name', 'gpu', 'adapter', 'enabled', 'draining', 'max_concurrency', 'workflows')}
            item.update(health=health, active_jobs=len(active), review_jobs=sum(j['status'] == 'review' for j in active),
                        free_slots=max(0, node['max_concurrency'] - max(len(active), health.get('remote_load', 0)))
                        if node['enabled'] and not node['draining'] and health.get('healthy') else 0)
            if private:
                item.update(base_url=node['base_url'], catalog=node.get('catalog'),
                            api_key_configured=bool(node.get('api_key')), verify_workflows=node['verify_workflows'],
                            poll_failure_seconds=node['poll_failure_seconds'], max_job_seconds=node['max_job_seconds'])
            nodes.append(item)
        queue = self.accounts.rows("SELECT count(*) AS n,min(created_at) AS oldest FROM jobs WHERE status='queued'")[0]
        return {'nodes': nodes, 'queued': queue['n'], 'oldest_wait_seconds': max(0, int(time.time() - queue['oldest'])) if queue['oldest'] else 0,
                'healthy_nodes': sum(n['enabled'] and n['health'].get('healthy', False) for n in nodes),
                'free_slots': sum(n['free_slots'] for n in nodes), 'configured': self.configured}

    def queue_details(self, jobs):
        if not jobs or not any(job['status'] == 'queued' for job in jobs):
            return
        ordered = self.accounts.rows(QUEUE_ORDER, (time.time(),))
        positions = {job['id']: index for index, job in enumerate(ordered, 1)}
        snapshot = self.snapshot()
        metrics = {}
        for job in jobs:
            if job['status'] != 'queued':
                continue
            job['queue_position'] = positions.get(job['id'])
            workflow = job['workflow']
            if workflow not in metrics:
                recent = self.accounts.rows(
                    "SELECT updated_at-submitted_at AS elapsed FROM jobs WHERE workflow=? AND status='done' AND submitted_at IS NOT NULL AND updated_at>submitted_at ORDER BY updated_at DESC LIMIT 20",
                    (workflow,))
                slots = sum(node['max_concurrency'] for node in snapshot['nodes'] if node['enabled'] and
                            not node['draining'] and node['health'].get('healthy') and
                            workflow in node['health'].get('available_workflows', []))
                metrics[workflow] = (median(r['elapsed'] for r in recent) if len(recent) >= 3 else None, slots)
            typical, slots = metrics[workflow]
            if typical is not None and slots and job['queue_position']:
                job['estimated_wait_seconds'] = round(typical * (job['queue_position']-1 + int(snapshot['free_slots']==0)) / slots)

    def event(self, db, job, node, event):
        db.execute('INSERT INTO gpu_dispatch_events(job_id,node_id,event,created_at) VALUES(?,?,?,?)',
                   (job, node, event, time.time()))

    def claim(self, node, job):
        candidates = self.nodes()
        node = next((n for n in candidates if n['id'] == node['id']), None)
        if not node or not node['enabled'] or node['draining']:
            return False
        with self.accounts.transaction() as db:
            count = db.execute("SELECT count(*) FROM jobs WHERE node_id=? AND status IN ('preparing','submitting','running','review')", (node['id'],)).fetchone()[0]
            user_active = db.execute(f"SELECT count(*) FROM jobs WHERE user_id=? AND status IN {ACTIVE_STATUSES}",
                                     (job['user_id'],)).fetchone()[0]
            if user_active >= self.user_concurrency:
                return False
            if count >= node['max_concurrency']:
                return False
            ranked = []
            for candidate in candidates:
                status = db.execute('SELECT payload FROM gpu_node_health WHERE node_id=?', (candidate['id'],)).fetchone()
                health = json.loads(status['payload']) if status else {}
                if not (candidate['enabled'] and not candidate['draining'] and health.get('healthy')
                        and time.time() - health.get('checked_at', 0) <= 15
                        and job['workflow'] in health.get('available_workflows', [])):
                    continue
                occupied = db.execute("SELECT count(*) FROM jobs WHERE node_id=? AND status IN ('preparing','submitting','running','review')", (candidate['id'],)).fetchone()[0]
                load = max(occupied, health.get('remote_load', 0))
                if load < candidate['max_concurrency']:
                    last = db.execute('SELECT max(created_at) FROM gpu_dispatch_events WHERE node_id=? AND event=?', (candidate['id'], 'claimed')).fetchone()[0] or 0
                    ranked.append((load / candidate['max_concurrency'], last, candidate['id']))
            own_rank = next((rank for rank in ranked if rank[2] == node['id']), None)
            # Equal fresh nodes may race to claim distinct jobs atomically.
            # Forcing the ID tie-break would unnecessarily stall one node while
            # the other worker has not claimed its first job yet.
            if ranked and own_rank and min(ranked)[:2] < own_rank[:2]:
                return False
            changed = db.execute("UPDATE jobs SET status='preparing',node_id=?,updated_at=?,wait_reason=NULL WHERE id=? AND status='queued' AND retry_after<=?", (node['id'], time.time(), job['id'], time.time()))
            if changed.rowcount:
                self.event(db, job['id'], node['id'], 'claimed')
                return True
        return False

    def register_media(self, job, path):
        from studio_accounts import media_path
        remote = media_path(path)
        suffix = Path(urllib.parse.urlsplit(remote).path).suffix
        if suffix.lower() not in ('.mp4', '.webm', '.mov', '.mkv', '.png', '.jpg', '.jpeg', '.webp', '.wav', '.mp3'):
            suffix = ''
        identifier = job.get('node_id') or 'primary'
        # Distinct node/instance counters may produce exactly the same filename.
        logical = '/output/lichtv-nodes/' + identifier + '/' + job['id'] + '/' + hashlib.sha256(remote.encode()).hexdigest()[:20] + suffix
        media = self.accounts.media(job['user_id'], logical, 'output', job['id'])
        with self.accounts.transaction() as db:
            db.execute('INSERT OR IGNORE INTO gpu_artifacts VALUES(?,?,?)', (media['id'], identifier, remote))
        return media

    def open_media(self, media, headers=None):
        from studio_accounts import media_path
        origin = self.accounts.rows('SELECT * FROM gpu_artifacts WHERE media_id=?', (media['id'],))
        node_id, path = (origin[0]['node_id'], origin[0]['remote_path']) if origin else ('primary', media['path'])
        return self.request(self.node(node_id), media_path(path), headers=headers or {}, raw=True, timeout=120)

    def upload_reference(self, user_id, value, node):
        if not value:
            return ''
        canvas = self.runtime.canvas
        asset = canvas.reference_asset(user_id, value)
        if asset is None:
            if node['id'] == 'primary':
                return value  # Authorized historical input already on this node.
            # Old input-only references must be copied from their original server.
            parent = str(Path(value).parent)
            query = urllib.parse.urlencode({'filename': Path(value).name, 'subfolder': '' if parent == '.' else parent, 'type': 'input'})
            with self.request(self.node('primary'), '/api/comfy/view?' + query, raw=True, timeout=60) as response:
                content = response.read(20 * 1024 * 1024 + 1)
            saved = canvas.upload(user_id, Path(value).name, content)
            asset = canvas.asset(user_id, saved['asset_id'])
        cached = self.accounts.rows('SELECT input_name FROM gpu_uploads WHERE node_id=? AND asset_id=?', (node['id'], asset['id']))
        if cached:
            return cached[0]['input_name']
        content = canvas.bytes(asset)
        from PIL import Image
        with Image.open(io.BytesIO(content)) as image:
            image.verify()
        boundary = 'LichTV' + secrets.token_hex(12)
        filename = 'lichtv_' + user_id + '_' + asset['id'] + '.png'
        body = f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{filename}"\r\nContent-Type: image/png\r\n\r\n'.encode() + content + f'\r\n--{boundary}--\r\n'.encode()
        headers = {'Content-Type': 'multipart/form-data; boundary=' + boundary}
        if node.get('api_key'):
            headers['Authorization'] = 'Bearer ' + node['api_key']
        with urllib.request.urlopen(urllib.request.Request(node['base_url'] + '/api/comfy/upload/file', data=body, headers=headers), timeout=120) as response:
            result = json.load(response)
        name = (result.get('subfolder', '').strip('/') + '/' + result['name']).lstrip('/')
        if not name or '..' in name.split('/'):
            raise HTTPException(502, '节点返回的参考图文件名无效')
        with self.accounts.transaction() as db:
            db.execute('INSERT OR REPLACE INTO gpu_uploads VALUES(?,?,?)', (node['id'], asset['id'], name))
        return name

    def upload_video_output(self, owner, asset_id, node):
        rows=self.accounts.rows("SELECT * FROM media WHERE id=? AND user_id=? AND kind='output' AND lower(path) LIKE '%.mp4'",
                                (asset_id,owner))
        if not rows:
            raise HTTPException(404,'视频素材不存在')
        limit=100*1024*1024
        with self.open_media(rows[0]) as response:
            content=response.read(limit+1)
        if not (12<=len(content)<=limit) or b'ftyp' not in content[:32]:
            raise HTTPException(422,'视频后期需要有效且小于 100 MiB 的 MP4')
        boundary='LichTV'+secrets.token_hex(12)
        filename=f'lichtv-video-{asset_id}.mp4'
        body=(f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{filename}"\r\nContent-Type: video/mp4\r\n\r\n'.encode()
              +content+f'\r\n--{boundary}--\r\n'.encode())
        headers={'Content-Type':'multipart/form-data; boundary='+boundary}
        if node.get('api_key'):
            headers['Authorization']='Bearer '+node['api_key']
        request=urllib.request.Request(node['base_url']+'/api/comfy/upload/file',data=body,headers=headers)
        with urllib.request.urlopen(request,timeout=120) as response:
            result=json.load(response)
        path=(result.get('subfolder','').strip('/')+'/'+result['name']).lstrip('/')
        if not path or any(part in ('','.','..') for part in path.split('/')) or '\\' in path:
            raise HTTPException(502,'节点返回的素材路径无效')
        return path

    def bind_payload(self, node, job):
        payload = json.loads(job['payload'])
        plan = next(p for p in self.catalog(node) if p['id'] == job['workflow'])
        target = copy.deepcopy(plan['workflow_template'])
        config = target['_api_config']
        values = dict(plan['input_values'])
        if not plan.get('duration_key'):
            from studio_asset_pipeline import image_size_fields
            for key, alias in zip(image_size_fields(plan), ('lichtv_image_width','lichtv_image_height')):
                if not config['enabledParams'].get(key) and type(payload['input_values'].get(alias)) is int:
                    config['enabledParams'][key]=True
                    config.setdefault('apiNames',{})[key]=alias
        first = ''
        for key, on in config['enabledParams'].items():
            if not on:
                continue
            number, field = key.rsplit(':', 1)
            alias = config.get('apiNames', {}).get(key, field)
            value = payload['input_values'].get(alias, values.get(alias))
            if plan.get('postprocess') and alias=='ref_video_0':
                value=self.upload_video_output(job['user_id'],value,node)
            elif alias.startswith('ref_image_') or field.startswith('ref_image_') or field in ('image', 'image_path'):
                value = self.upload_reference(job['user_id'], value, node)
                first = first or value
            if key == plan.get('duration_key'):
                value = str(job['seconds']) if isinstance(target[number]['inputs'][field], str) else job['seconds']
            values[alias] = value
            target[number]['inputs'][field] = value
            config.setdefault('formValues', {})[key] = value
        if not first and plan.get('image_slots'):
            # Some installed image workflows expose no image API alias at all;
            # the canonical server graph carries the owned reference in a
            # hidden LoadImage slot. Copy that material to the selected node too.
            source_plan = next(p for p in self.runtime.catalog if p['id'] == job['workflow'])
            for key in source_plan.get('image_slots', []):
                number, field = key.rsplit(':', 1)
                value = payload['workflow_template'][number]['inputs'][field]
                if value:
                    first = self.upload_reference(job['user_id'], value, node)
                    break
        for key in plan.get('image_slots', []):
            if not config['enabledParams'].get(key):
                if not first:
                    raise HTTPException(422, '图像工作流缺少参考素材')
                number, field = key.rsplit(':', 1)
                target[number]['inputs'][field] = first
                config.setdefault('formValues', {})[key] = first
        if size:=payload.get('_lichtv_delivery_size'):
            from studio_asset_pipeline import apply_delivery_size, delivery_sinks
            sinks=delivery_sinks(plan)
            if not sinks:
                raise HTTPException(422,'来源节点无法应用交付尺寸')
            apply_delivery_size(target,sinks,*size)
        if (seed:=payload.get('_lichtv_partner_seed')) is not None:
            from studio_partner_runner import set_seed
            set_seed(target,values,seed)
        return {'workflow_id': plan.get('submit_workflow_id', plan['id']), 'workflow_template': target,
                'input_values': values, 'source': 'api', 'client_id': payload['client_id']}

    def dispatch(self, node, job):
        try:
            payload = self.bind_payload(node, job)
        except Exception as error:
            if isinstance(error,HTTPException) and error.status_code in (404,422) and job['workflow'].startswith(('API-M20','API-Z10')):
                self.accounts.finish(job['id'],False,error=error.detail)
                return
            # No inference POST has happened: safe to keep the paid job queued.
            with self.accounts.transaction() as db:
                db.execute("UPDATE jobs SET status='queued',node_id=NULL,retry_after=?,wait_reason=?,updated_at=? WHERE id=? AND status='preparing'", (time.time() + 30, '等待参考素材或节点预设恢复，可取消退款', time.time(), job['id']))
                self.event(db, job['id'], node['id'], 'preparation_deferred')
            return
        with self.accounts.transaction() as db:
            changed = db.execute("UPDATE jobs SET status='submitting',dispatch_payload=?,updated_at=? WHERE id=? AND status='preparing'", (json.dumps(payload, ensure_ascii=False), time.time(), job['id']))
            if not changed.rowcount:
                return
            self.event(db, job['id'], node['id'], 'submitting')
        try:
            result = self.request(node, '/api/workflow/generate', payload, timeout=180)
            prompt_id = result.get('prompt_id')
            if not prompt_id:
                if result.get('error') or result.get('success') is False:
                    self.accounts.finish(job['id'], False, error='节点拒绝任务，积分已退回')
                else:
                    self.runtime.review(job['id'], '节点未返回GPU任务号，需核对来源节点；不会自动重试')
                return
            with self.accounts.transaction() as db:
                db.execute("UPDATE jobs SET status='running',prompt_id=?,submitted_at=?,updated_at=?,poll_failed_at=NULL WHERE id=? AND status='submitting'", (str(prompt_id), time.time(), time.time(), job['id']))
                self.event(db, job['id'], node['id'], 'accepted')
        except urllib.error.HTTPError as error:
            if 400 <= error.code < 500 and error.code != 408:
                self.accounts.finish(job['id'], False, error=f'节点拒绝请求（HTTP {error.code}），积分已退回')
            else:
                self.runtime.review(job['id'], '提交响应异常，需核对来源节点；不会自动重试')
        except Exception:
            self.runtime.review(job['id'], '提交连接中断，需核对来源节点；不会自动重试')

    def poll(self, node, job):
        try:
            result = self.request(node, '/api/workflow/result?prompt_id=' + urllib.parse.quote(job['prompt_id']), timeout=10)
            with self.accounts.transaction() as db:
                progress = result.get('progress')
                if isinstance(progress, dict) and isinstance(progress.get('value'), (int,float)) and isinstance(progress.get('max'), (int,float)) and progress['max'] > 0:
                    progress = 100 * progress['value'] / progress['max']
                elif not isinstance(progress, (int,float)) or isinstance(progress, bool):
                    progress = None
                if progress is not None and not 0 <= progress <= 100:
                    progress = None
                db.execute('UPDATE jobs SET poll_failed_at=NULL,progress=coalesce(?,progress) WHERE id=?', (progress,job['id']))
            if job.get('cancel_requested') and result.get('pending') is False:
                self.accounts.finish(job['id'], False)
                return
            if job.get('cancel_requested') and result.get('pending') is True:
                queue = self.request(node, '/api/comfy/proxy/queue', timeout=5)
                prompt = job['prompt_id']
                if any(isinstance(item,list) and len(item)>1 and item[1]==prompt for item in queue.get('queue_pending',[])):
                    self.request(node, '/api/comfy/proxy/queue', {'delete':[prompt]}, timeout=5)
                    queue = self.request(node, '/api/comfy/proxy/queue', timeout=5)
                    if all(isinstance(queue.get(key),list) for key in ('queue_pending','queue_running')) and not any(
                            isinstance(item,list) and len(item)>1 and item[1]==prompt
                            for key in ('queue_pending','queue_running') for item in queue[key]):
                        self.accounts.finish(job['id'], False)
                        return
            if result.get('error') or result.get('status') in ('failed', 'error'):
                self.accounts.finish(job['id'], False, error='工作流执行失败，积分已退回')
            elif result.get('pending') is False:
                if result.get('results') or result.get('outputs'):
                    published = self.runtime.publish(job, result)
                    if published.get('results') or published.get('outputs'):
                        locked=json.loads(job['payload']).get('_lichtv_reference_lock')
                        if locked and hasattr(self.runtime,'director'):
                            try:
                                score=self.runtime.director.reference_consistency(job,published,locked)
                            except Exception:
                                score=None
                            if score:
                                published['reference_consistency']=score
                        saved = self.accounts.finish(job['id'], True, published)
                        if saved and hasattr(self.runtime, 'canvas'):
                            self.runtime.canvas.published(job, published)
                    else:
                        self.accounts.finish(job['id'], False, error='任务只返回临时预览，未生成正式文件，积分已退回')
                else:
                    self.accounts.finish(job['id'], False, error='任务没有产出文件，积分已退回')
            elif time.time() - (job.get('submitted_at') or job['updated_at']) > node['max_job_seconds']:
                self.runtime.review(job['id'], '运行超时，需在来源节点核对；不会转移或重试')
        except Exception:
            failed_at = job.get('poll_failed_at') or time.time()
            with self.accounts.transaction() as db:
                db.execute('UPDATE jobs SET poll_failed_at=? WHERE id=? AND status=\'running\'', (failed_at, job['id']))
            if time.time() - failed_at >= node['poll_failure_seconds']:
                self.runtime.review(job['id'], '来源节点持续离线，需核对GPU任务；积分暂保留，不会重复派发')

    def order_for_node(self, node_id, queued, now=None):
        if len(queued) <= 1:
            return queued
        last_wf = self.last_workflow.get(node_id)
        if not last_wf:
            rows = self.accounts.rows(
                """SELECT j.workflow FROM gpu_dispatch_events e JOIN jobs j ON j.id=e.job_id
                   WHERE e.node_id=? AND e.event='claimed' ORDER BY e.id DESC LIMIT 1""",
                (node_id,),
            )
            last_wf = rows[0]['workflow'] if rows else None
            if last_wf:
                self.last_workflow[node_id] = last_wf
        if not last_wf:
            return queued
        stamp = time.time() if now is None else now
        if stamp - queued[0]['created_at'] >= AFFINITY_MAX_WAIT_SECONDS:
            return queued
        if self.affinity_streak.get(node_id, 0) >= AFFINITY_MAX_STREAK:
            return queued
        same = [job for job in queued if job['workflow'] == last_wf]
        if not same or len(same) == len(queued):
            return queued
        other = [job for job in queued if job['workflow'] != last_wf]
        return same + other

    def step(self, identifier):
        lock = self.node_locks.setdefault(identifier, threading.Lock())
        if not lock.acquire(blocking=False):
            return
        try:
            node = self.node(identifier)
            for job in self.active(identifier):
                if job['status'] == 'running':
                    self.poll(node, job)
            health = self.health(node)
            if not node['enabled'] or node['draining'] or not health.get('healthy'):
                return
            capacity = node['max_concurrency'] - max(len(self.active(identifier)), health.get('remote_load', 0))
            if capacity <= 0:
                return
            # Per-user round robin with bounded workflow affinity maximizes warm-cache hits without starvation.
            now = time.time()
            queued = self.order_for_node(identifier, self.accounts.rows(QUEUE_ORDER, (now,)), now=now)
            for job in queued:
                if capacity <= 0:
                    break
                if job['workflow'] not in health.get('available_workflows', []):
                    continue
                if hasattr(self.runtime, 'director') and not self.runtime.director.ready(job):
                    continue
                if self.claim(node, job):
                    prev_wf = self.last_workflow.get(identifier)
                    self.affinity_streak[identifier] = self.affinity_streak.get(identifier, 0) + 1 if job['workflow'] == prev_wf else 1
                    self.last_workflow[identifier] = job['workflow']
                    self.dispatch(node, job)
                    capacity -= 1
        finally:
            lock.release()

    def recover(self):
        with self.accounts.transaction() as db:
            db.execute("UPDATE jobs SET status='queued',node_id=NULL,wait_reason='服务重启，重新准备素材' WHERE status='preparing'")
            db.execute("UPDATE jobs SET status='review',error='提交时服务重启，需在来源GPU节点核对，禁止自动重试' WHERE status='submitting'")

    def explain_waiting(self):
        nodes = self.snapshot()['nodes']
        for job in self.accounts.rows("SELECT id,user_id,workflow,wait_reason FROM jobs WHERE status='queued' AND retry_after<=? LIMIT 500", (time.time(),)):
            compatible = [n for n in nodes if n['enabled'] and not n['draining'] and job['workflow'] in n['workflows']]
            reason = '等待GPU空闲任务位'
            if not compatible:
                reason = '暂无启用且兼容此工作流的节点，可等待扩容或取消退款'
            elif not any(n['health'].get('healthy') and job['workflow'] in n['health'].get('available_workflows', []) for n in compatible):
                reason = '等待兼容节点、模型工作流或连接恢复，可取消退款'
            active = self.accounts.rows(f"SELECT count(*) AS n FROM jobs WHERE user_id=? AND status IN {ACTIVE_STATUSES}", (job['user_id'],))[0]['n']
            if active >= self.user_concurrency:
                reason = '本账号已有执行中的或待核对任务，等待释放并发名额'
            if job['wait_reason'] != reason:
                with self.accounts.transaction() as db:
                    db.execute("UPDATE jobs SET wait_reason=? WHERE id=? AND status='queued' AND retry_after<=?", (reason, job['id'], time.time()))

    def work(self):
        self.recover()
        futures = {}
        with concurrent.futures.ThreadPoolExecutor(max_workers=32, thread_name_prefix='lichtv-gpu-node') as pool:
            while not self.runtime.stop.is_set():
                try:
                    nodes = self.nodes()
                    # Idle-capacity nodes first; each worker has its own transport.
                    nodes.sort(key=lambda n: (len(self.active(n['id'])) / n['max_concurrency'], n['id']))
                    for node in nodes:
                        old = futures.get(node['id'])
                        if old is None or old.done():
                            futures[node['id']] = pool.submit(self.step, node['id'])
                    self.explain_waiting()
                except Exception:
                    pass
                self.runtime.wake.wait(3)
                self.runtime.wake.clear()

    def acquire(self):
        if self.process_lock is not None:
            return
        self.process_lock = (self.accounts.root / 'gpu-scheduler.lock').open('a')
        try:
            fcntl.flock(self.process_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            self.process_lock.close()
            self.process_lock = None
            raise RuntimeError('Only one GPU scheduler process may use this data directory') from None

    def start(self):
        self.acquire()
        threading.Thread(target=self.work, name='lichtv-gpu-pool', daemon=True).start()


def install(app, runtime, user):
    fleet = runtime.fleet
    @app.get('/scheduler/status')
    def status(request: Request):
        user(request)
        data = fleet.snapshot()
        return {key: data[key] for key in ('queued', 'oldest_wait_seconds', 'healthy_nodes', 'free_slots')}
    @app.get('/software/gpu-nodes')
    def nodes(request: Request):
        runtime.operations.authorize(user(request))
        return fleet.snapshot(private=True)
    @app.put('/software/gpu-nodes')
    def save(body: PoolInput, request: Request):
        actor = user(request)
        runtime.operations.authorize(actor)
        fleet.save(body, actor)
        return {'success': True}
    @app.post('/software/gpu-nodes/probe')
    def probe(request: Request):
        runtime.operations.authorize(user(request))
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(lambda n: fleet.health(n, force=True), fleet.nodes()))
        return fleet.snapshot(private=True)
