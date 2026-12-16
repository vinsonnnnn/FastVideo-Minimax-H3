"""Local account ledger and a durable, metered multi-node GPU queue.

Mount through install() in studio_api. No payment success is inferred from a
browser return URL: verified provider transactions or verified manual receipts credit an order.
"""
import argparse
import asyncio
import contextlib
import contextvars
import hashlib
import hmac
import json
import re
import secrets
import sqlite3
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from fastapi import HTTPException, Request, UploadFile, File
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, StrictInt

from studio_ratios import IMAGE_RATIOS, ORIGINAL_RATIOS, VIDEO_RATIOS, video_dimensions
from studio_wallet import BONUS, DEVICE_COOKIE, GRANT_ROLES, READ_ROLES, Wallet, expiration, ledger_rows, request_ip

CURRENT_USER = contextvars.ContextVar('lichtv_user', default=None)
PACKAGES = [{'id': 'p20', 'credits': 20, 'price_cents': 200},
            {'id': 'p100', 'credits': 100, 'price_cents': 950},
            {'id': 'p1000', 'credits': 1000, 'price_cents': 9300},
            {'id': 'p10000', 'credits': 10000, 'price_cents': 92000}]
SESSION_SECONDS = 7 * 86400
COOKIE = 'lichtv_session'


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def password_hash(password):
    salt = secrets.token_hex(16)
    value = hashlib.pbkdf2_hmac('sha256', password.encode(), bytes.fromhex(salt), 600_000).hex()
    return f'pbkdf2_sha256$600000${salt}${value}'


def password_valid(password, stored):
    _, count, salt, expected = stored.split('$')
    actual = hashlib.pbkdf2_hmac('sha256', password.encode(), bytes.fromhex(salt), int(count)).hex()
    return hmac.compare_digest(actual, expected)


class Accounts:
    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.path = self.root / 'accounts.sqlite3'
        with self.connect() as db:
            db.executescript('''
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS counters(name TEXT PRIMARY KEY,value INTEGER NOT NULL);
                INSERT OR IGNORE INTO counters VALUES('registrations',0);
                CREATE TABLE IF NOT EXISTS users(
                    id TEXT PRIMARY KEY,username TEXT NOT NULL,normalized TEXT UNIQUE NOT NULL,
                    password TEXT NOT NULL,role TEXT NOT NULL DEFAULT 'member',
                    status TEXT NOT NULL DEFAULT 'active',signup_seq INTEGER UNIQUE,
                    credits INTEGER NOT NULL DEFAULT 0 CHECK(credits>=0),created_at REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS sessions(
                    token TEXT PRIMARY KEY,user_id TEXT NOT NULL,csrf TEXT NOT NULL,expires REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS ledger(
                    id INTEGER PRIMARY KEY,user_id TEXT NOT NULL,delta INTEGER NOT NULL,
                    balance INTEGER NOT NULL,kind TEXT NOT NULL,reference TEXT UNIQUE NOT NULL,
                    reason TEXT NOT NULL,actor TEXT,created_at REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS orders(
                    id TEXT PRIMARY KEY,user_id TEXT NOT NULL,package TEXT NOT NULL,
                    credits INTEGER NOT NULL,price_cents INTEGER NOT NULL,status TEXT NOT NULL,
                    receipt TEXT UNIQUE,actor TEXT,created_at REAL NOT NULL,paid_at REAL);
                CREATE TABLE IF NOT EXISTS jobs(
                    id TEXT PRIMARY KEY,user_id TEXT NOT NULL,idem TEXT NOT NULL,body_hash TEXT NOT NULL,
                    workflow TEXT NOT NULL,seconds INTEGER NOT NULL,cost INTEGER NOT NULL,
                    payload TEXT NOT NULL,status TEXT NOT NULL,prompt_id TEXT,result TEXT,
                    error TEXT,created_at REAL NOT NULL,updated_at REAL NOT NULL,
                    UNIQUE(user_id,idem));
                CREATE TABLE IF NOT EXISTS media(
                    id TEXT PRIMARY KEY,user_id TEXT NOT NULL,path TEXT NOT NULL,kind TEXT NOT NULL,
                    job_id TEXT,UNIQUE(user_id,path));
                CREATE INDEX IF NOT EXISTS jobs_queue ON jobs(status,created_at);
                CREATE TABLE IF NOT EXISTS rate_limits(key TEXT PRIMARY KEY,count INTEGER NOT NULL,until REAL NOT NULL);
            ''')
            columns={r['name'] for r in db.execute('PRAGMA table_info(jobs)')}
            for field,kind in [('input_json','TEXT'),('hidden_at','REAL'),('cancel_requested','REAL')]:
                if field not in columns:
                    db.execute('ALTER TABLE jobs ADD COLUMN '+field+' '+kind)
        self.path.chmod(0o600)
        self.wallet = Wallet(self)

    def connect(self):
        db = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA busy_timeout=30000')
        return db

    @contextlib.contextmanager
    def transaction(self):
        with contextlib.closing(self.connect()) as db:
            db.execute('BEGIN IMMEDIATE')
            try:
                yield db
                db.commit()
            except BaseException:
                db.rollback()
                raise

    def rows(self, sql, args=()):
        with contextlib.closing(self.connect()) as db:
            return [dict(row) for row in db.execute(sql, args)]

    @staticmethod
    def public(user):
        return {key: user[key] for key in ('id', 'username', 'role', 'status', 'signup_seq', 'credits', 'created_at')} | {'internal': bool(dict(user).get('internal'))}

    def limit(self, key, maximum, window):
        with self.transaction() as db:
            row = db.execute('SELECT * FROM rate_limits WHERE key=?', (key,)).fetchone()
            count = row['count'] + 1 if row and row['until'] > time.time() else 1
            until = row['until'] if row and row['until'] > time.time() else time.time() + window
            if count > maximum:
                raise HTTPException(429, '操作太频繁，请稍后重试')
            db.execute('INSERT OR REPLACE INTO rate_limits VALUES(?,?,?)', (key, count, until))

    def change(self, db, user_id, delta, kind, reference, reason, actor=None):
        return self.wallet.change(db, user_id, delta, kind, reference, reason, actor)

    def record_change(self, db, user_id, delta, kind, reference, reason, actor=None):
        if db.execute('SELECT 1 FROM ledger WHERE reference=?', (reference,)).fetchone():
            return False
        row = db.execute('UPDATE users SET credits=credits+? WHERE id=? AND credits+?>=0 RETURNING credits',
                         (delta, user_id, delta)).fetchone()
        if not row:
            raise HTTPException(402, '积分不足，请先充值')
        db.execute('INSERT INTO ledger(user_id,delta,balance,kind,reference,reason,actor,created_at) VALUES(?,?,?,?,?,?,?,?)',
                   (user_id, delta, row['credits'], kind, reference, reason, actor, time.time()))
        return True

    def register(self, username, password, admin=False, *, device=None, ip=None):
        username = username.strip()
        if not re.fullmatch(r'[\w\-\u4e00-\u9fff]{3,32}', username) or not 10 <= len(password) <= 128:
            raise HTTPException(422, '账号须为3–32位字母、数字、中文或下划线；密码须为10–128位')
        encoded = password_hash(password)
        user_id = secrets.token_hex(16)
        try:
            with self.transaction() as db:
                sequence = None
                if not admin:
                    sequence = db.execute("UPDATE counters SET value=value+1 WHERE name='registrations' RETURNING value").fetchone()[0]
                db.execute('INSERT INTO users(id,username,normalized,password,role,signup_seq,created_at) VALUES(?,?,?,?,?,?,?)',
                           (user_id, username, username.casefold(), encoded, 'admin' if admin else 'member', sequence, time.time()))
                if sequence:
                    self.wallet.register(db, user_id, username.casefold(), device, ip, time.time())
        except sqlite3.IntegrityError:
            raise HTTPException(409, '该账号已注册') from None
        return self.public(self.rows('SELECT * FROM users WHERE id=?', (user_id,))[0])

    def authenticate(self, token):
        if not token:
            return None
        rows = self.rows('SELECT u.*,s.csrf FROM users u JOIN sessions s ON s.user_id=u.id '
                         "WHERE s.token=? AND s.expires>? AND u.status='active'", (digest(token), time.time()))
        if not rows:
            return None
        account=rows[0]
        self.wallet.reconcile(account['id'])
        latest=self.rows("""SELECT credits, EXISTS(SELECT 1 FROM credit_internal WHERE name=users.normalized)
                            AS internal FROM users WHERE id=?""",(account['id'],))[0]
        return account | latest

    def new_session(self, user_id):
        token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(24)
        with self.transaction() as db:
            db.execute('DELETE FROM sessions WHERE expires<?', (time.time(),))
            db.execute('INSERT INTO sessions VALUES(?,?,?,?)', (digest(token), user_id, csrf, time.time() + SESSION_SECONDS))
        return token, csrf

    def create_job(self, user, body, payload, seconds, node_aliases=(), *, partner_job=False):
        fingerprint=dict(body)
        for key in ('script_id','project_id','scene_id','asset_key','images','reference_strength','asset_view','video_media_id','style_id','skip_continuity'):
            if not fingerprint.get(key):fingerprint.pop(key,None)
        content = json.dumps(fingerprint, sort_keys=True, ensure_ascii=False)
        body_hash = digest(content)
        cost = 0 if partner_job else seconds * 2
        with self.transaction() as db:
            existing = db.execute('SELECT * FROM jobs WHERE user_id=? AND idem=?', (user['id'], body['idempotency_key'])).fetchone()
            if existing:
                if existing['body_hash'] != body_hash:
                    raise HTTPException(409, '重复提交标识对应的内容不同，请重新提交')
                return self.job_public(dict(existing))
            if body.get('node_shot_id'):
                identifiers=(body['node_shot_id'],*node_aliases)
                slots=','.join('?' for _ in identifiers)
                if db.execute(
                    f"SELECT 1 FROM jobs WHERE user_id=? AND json_extract(context_json,'$.node_graph_id')=? "
                    f"AND json_extract(context_json,'$.node_shot_id') IN ({slots}) AND status IN ('queued','preparing','submitting','running','review')",
                    (user['id'],body['node_graph_id'],*identifiers)).fetchone():
                    raise HTTPException(409,'该镜头已有待处理任务')
            active = db.execute("SELECT COUNT(*) FROM jobs WHERE user_id=? AND status IN ('queued','frozen','preparing','submitting','running','review')", (user['id'],)).fetchone()[0]
            if active >= 30:
                raise HTTPException(429, '待处理任务最多30个，请等待完成')
            job_id = secrets.token_hex(16)
            if not partner_job:
                self.change(db, user['id'], -cost, 'generation', 'job:' + job_id, f'视频{seconds}秒 × 2积分' if cost else '图像生成（暂不扣视频积分）')
            stamp = time.time()
            db.execute('INSERT INTO jobs(id,user_id,idem,body_hash,workflow,seconds,cost,payload,status,created_at,updated_at) '
                       "VALUES(?,?,?,?,?,?,?,?, 'queued',?,?)", (job_id, user['id'], body['idempotency_key'], body_hash,
                        body['workflow_id'], seconds, cost, json.dumps(payload, ensure_ascii=False), stamp, stamp))
            if payload.get('_lichtv_image_style'):
                body={**body,'image_style':payload['_lichtv_image_style']}
            context={key:body.get(key) for key in ('script_id','project_id','scene_id','asset_key','node_graph_id','node_shot_id','asset_view','video_media_id','image_style') if body.get(key)}
            if partner_job:
                context['partner_executor'] = True
            db.execute('UPDATE jobs SET input_json=? WHERE id=?',(content,job_id))
            if context:
                db.execute('UPDATE jobs SET context_json=? WHERE id=?',(json.dumps(context),job_id))
            return self.job_public(dict(db.execute('SELECT * FROM jobs WHERE id=?', (job_id,)).fetchone()))

    @staticmethod
    def job_public(row):
        result={key: (json.loads(row[key]) if key=='result' and row[key] else row[key]) for key in
                ('id','workflow','seconds','cost','status','prompt_id','result','error','created_at','updated_at')}
        result['context']=json.loads(row.get('context_json') or '{}')
        result['node_id']=row.get('node_id')
        result['wait_reason']=row.get('wait_reason')
        result['progress']=row.get('progress')
        result['submitted_at']=row.get('submitted_at')
        result['cancel_requested']=bool(row.get('cancel_requested'))
        return result

    @classmethod
    def admin_job_public(cls, row):
        item = cls.job_public(row)
        item['user_id'] = row['user_id']
        item['username'] = row.get('username', '')
        return item

    def finish(self, job_id, success, result=None, error=None):
        with self.transaction() as db:
            row = db.execute('SELECT * FROM jobs WHERE id=?', (job_id,)).fetchone()
            if not row or row['status'] in ('done', 'failed', 'cancelled'):
                return
            if row['cancel_requested']:
                self.change(db,row['user_id'],row['cost'],'refund','refund:'+job_id,'取消任务')
                db.execute("UPDATE jobs SET status='cancelled',updated_at=?,wait_reason=NULL WHERE id=?",(time.time(),job_id))
                return False
            if not success and not json.loads(dict(row).get('context_json') or '{}').get('partner_executor'):
                self.change(db, row['user_id'], row['cost'], 'refund', 'refund:' + job_id, '任务失败，积分退回')
            db.execute('UPDATE jobs SET status=?,result=?,error=?,updated_at=? WHERE id=?',
                       ('done' if success else 'failed', json.dumps(result) if result else None, error, time.time(), job_id))
            return True

    def confirm_order(self, actor, order_id, receipt):
        if actor['role'] != 'admin':
            raise HTTPException(403, '需要管理员权限')
        if len(receipt.strip()) < 4:
            raise HTTPException(422, '请填写核验过的收款流水号')
        try:
            with self.transaction() as db:
                row = db.execute('SELECT * FROM orders WHERE id=?', (order_id,)).fetchone()
                if not row:
                    raise HTTPException(404, '订单不存在')
                if 'channel' in row.keys() and row['channel'] != 'manual':
                    raise HTTPException(409, '在线支付订单只能由支付平台验签确认，请查询支付状态')
                if row['status'] == 'paid':
                    if row['receipt'] != receipt.strip():
                        raise HTTPException(409, '订单已使用另一流水入账')
                    return
                self.change(db, row['user_id'], row['credits'], 'topup', 'order:' + order_id,
                            f'充值订单{order_id}', actor['id'])
                db.execute("UPDATE orders SET status='paid',receipt=?,actor=?,paid_at=? WHERE id=?",
                           (receipt.strip(), actor['id'], time.time(), order_id))
        except sqlite3.IntegrityError:
            raise HTTPException(409, '该收款流水已经用于其他订单') from None

    def media(self, user_id, path, kind, job_id=None):
        path = media_path(path)
        with self.transaction() as db:
            db.execute('INSERT OR IGNORE INTO media VALUES(?,?,?,?,?)', (secrets.token_hex(16), user_id, path, kind, job_id))
            return dict(db.execute('SELECT * FROM media WHERE user_id=? AND path=?', (user_id, path)).fetchone())


def media_path(value):
    parsed = urllib.parse.urlsplit(value)
    if parsed.scheme or parsed.netloc:
        raise HTTPException(400, '只允许当前生成服务的文件')
    path = urllib.parse.unquote(parsed.path).removeprefix('/lichtv')
    if '..' in path.split('/') or not (path.startswith('/output/') or path == '/api/comfy/view'):
        raise HTTPException(400, '文件路径不合法')
    query = urllib.parse.parse_qs(parsed.query)
    if path == '/api/comfy/view' and query.get('type', ['output'])[0] not in ('input', 'output'):
        raise HTTPException(400, '文件类别不合法')
    return path + ('?' + urllib.parse.urlencode(sorted(urllib.parse.parse_qsl(parsed.query))) if parsed.query else '')


class Input(BaseModel):
    model_config = ConfigDict(extra='forbid')


class Credentials(Input):
    username: str = Field(min_length=3, max_length=32)
    password: str = Field(min_length=10, max_length=128)


class PasswordChange(Input):
    current_password: str = Field(min_length=10, max_length=128)
    new_password: str = Field(min_length=10, max_length=128)


class OrderInput(Input):
    package_id: str
    channel: str = Field(default='manual', pattern=r'^(manual|alipay|wechatpay)$')
    idempotency_key: str | None = Field(default=None, min_length=8, max_length=100)


class ConfirmInput(Input):
    receipt: str = Field(min_length=4, max_length=120)
    verified_received: bool


class Adjustment(Input):
    delta: StrictInt = Field(ge=-100_000_000, le=100_000_000)
    expires_at: str | None = None
    confirmed: bool = False
    reason: str = Field(min_length=4, max_length=200)
    skip_continuity: bool = False
    idempotency_key: str = Field(min_length=8, max_length=100)


class AdminPasswordReset(Input):
    new_password: str = Field(min_length=10, max_length=128)


class AdminSetCredits(Input):
    target_credits: StrictInt = Field(ge=0, le=100_000_000)
    expires_at: str | None = None
    reason: str = Field(default='管理员配置积分', min_length=2, max_length=200)
    idempotency_key: str = Field(min_length=8, max_length=100)


class AdminJobAction(Input):
    reason: str = Field(default='', max_length=200)


class StatusInput(Input):
    status: str


VIDEO_QUALITIES = (0.4, 0.9, 2.0)

REFERENCE_STRENGTH_FIELDS = {'denoise','reference_strength','ref_strength'}


def video_qualities(plan):
    fields = {key.rsplit(':', 1)[1] for key, enabled in plan['workflow_template']['_api_config']['enabledParams'].items() if enabled}
    if {'aspect_ratio', 'megapixels'} <= fields or {'自定义宽','自定义高'}<=fields or plan['id'].startswith('API-U03'):
        return VIDEO_QUALITIES
    return ()


class Generation(Input):
    asset_key: str | None = Field(default=None,max_length=64)
    asset_view: str | None = Field(default=None,pattern=r'^(turnaround|front|side|back|closeup)$')
    workflow_id: str = Field(min_length=1, max_length=200)
    prompt: str = Field(min_length=1, max_length=20000)
    seconds: StrictInt = Field(default=5, ge=1, le=15)
    image: str | None = None
    images: list[str] = Field(default_factory=list, max_length=9)
    video_media_id: str | None = Field(default=None, pattern=r'^[0-9a-f]{32}$')
    script_id: str | None = None
    project_id: str | None = None
    scene_id: str | None = None
    aspect_ratio: str | None = Field(default=None, max_length=80)
    megapixels: float | None = Field(default=None, ge=0.15, le=2)
    style_id: str | None = Field(default=None,max_length=100)
    reference_strength: float | None = Field(default=None,ge=0,le=1,allow_inf_nan=False)
    skip_continuity: bool = False
    idempotency_key: str = Field(min_length=8, max_length=100)


class Runtime:
    def __init__(self, accounts, panel, catalog):
        self.accounts, self.panel = accounts, panel.rstrip('/')
        self.catalog = json.loads(Path(catalog).read_text()) if Path(catalog).exists() else []
        self.wake = threading.Event()
        self.stop = threading.Event()
        from studio_gpu_pool import Fleet
        self.fleet = Fleet(self)

    def upstream(self, path, payload=None, timeout=60):
        request = urllib.request.Request(self.panel + path,
                  data=json.dumps(payload).encode() if payload is not None else None,
                  headers={'Content-Type': 'application/json'})
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.load(response)

    def prepare(self, body, user):
        if hasattr(self,'operations'):self.operations.allow_generation(body.workflow_id)
        plan = next((item for item in self.catalog if item['id'] == body.workflow_id), None)
        if not plan:
            raise HTTPException(422, '该工作流尚未开放积分生成，请选择已接入的工作流')
        if plan.get('postprocess'):
            if not body.video_media_id or body.images or body.image or body.aspect_ratio or body.megapixels:
                raise HTTPException(422,'请选择本站已生成的 MP4 作为视频后期素材')
            if not self.accounts.rows("SELECT 1 FROM media WHERE id=? AND user_id=? AND kind='output' AND lower(path) LIKE '%.mp4'",
                                      (body.video_media_id,user['id'])):
                raise HTTPException(404,'视频素材不存在或不属于当前账号')
        elif body.video_media_id:
            raise HTTPException(422,'所选工作流不接收视频素材')
        if plan.get('duration_key') and body.megapixels is not None and body.megapixels not in video_qualities(plan):
            raise HTTPException(422, '该视频工作流未开放所选分辨率')
        field_names={key.rsplit(':',1)[-1] for key,on in plan['workflow_template']['_api_config']['enabledParams'].items() if on}
        from studio_asset_pipeline import delivery_sinks, image_options, image_size_fields, image_style_prompt, negative_style_prompt
        dimensions = () if plan.get('duration_key') else image_size_fields(plan)
        options = None if plan.get('duration_key') else image_options(plan)
        selected_style = None
        if body.style_id:
            if not options or not options['style_support']:
                raise HTTPException(422,'此工作流的风格固定，请使用支持风格提示词的图像工作流')
            selected_style = self.creative_library.style(user['id'],body.style_id)
        if body.aspect_ratio:
            if body.aspect_ratio in IMAGE_RATIOS:
                full_ratio = next(key for key in VIDEO_RATIOS if key.split()[0] == body.aspect_ratio.split()[0])
                body = body.model_copy(update={'aspect_ratio': full_ratio})
            supported = VIDEO_RATIOS if options is None else options['aspect_ratios']
            if body.aspect_ratio not in supported:
                raise HTTPException(422,'当前工作流不支持该画幅，请更换工作流')
        if options and body.megapixels is not None and not options['qualities'] and body.aspect_ratio:
            raise HTTPException(422,'当前工作流不支持指定基础像素')
        if body.reference_strength is not None and (plan.get('duration_key') or not field_names & REFERENCE_STRENGTH_FIELDS):
            raise HTTPException(422,'当前工作流没有可调参考强度')
        dependency,locked=None,{}
        if hasattr(self,'director'):
            if plan.get('duration_key'):
                locked=self.director.locked_references(user['id'],body)
            body,dependency=self.director.submission(body,user,plan,locked)
        requested_images = body.images or ([body.image] if body.image else [])
        if not plan.get('duration_key') and requested_images:
            from studio_asset_pipeline import image_capacity
            limit = image_capacity(plan)
            if any(requested_images[limit:]):
                raise HTTPException(422, f'所选生图工作流最多支持 {limit} 张参考图')
        if hasattr(self, 'canvas'):
            self.canvas.validate_context(user['id'], body.model_dump())
            resolved_images=[self.reference_value(user['id'], value) for value in requested_images]
        else:
            resolved_images=requested_images
        if plan.get('reference_required') and not plan.get('postprocess') and not any(resolved_images) and not dependency:
            raise HTTPException(422, '此工作流需要参考图，请先上传或选择U03文生视频')
        template = json.loads(json.dumps(plan['workflow_template']))
        config = template['_api_config']
        values = dict(plan['input_values'])
        image_size = self.apply_image_dimensions(template,config,values,dimensions,body) if dimensions else {}
        refs = []
        from studio_asset_pipeline import image_bindings
        image_fields=image_bindings(plan)
        prompt_set = False
        for key, enabled in config.get('enabledParams', {}).items():
            if not enabled:
                continue
            node, field = key.rsplit(':', 1)
            alias = config.get('apiNames', {}).get(key, field)
            value = values.get(alias, config.get('formValues', {}).get(key))
            if plan.get('postprocess') and alias=='ref_video_0':
                value=body.video_media_id
            elif field.startswith('ref_') or field in ('image', 'video', 'audio', 'image_path', 'video_path'):
                match=re.fullmatch(r'ref_image_(\d+)',alias)
                index=image_fields.get(key,int(match[1]) if match else 0)
                value=resolved_images[index] if 'image' in field and index<len(resolved_images) else ''
                refs.append(key)
                if value and not self.fleet.configured and not self.accounts.rows("SELECT 1 FROM media WHERE user_id=? AND path=? AND kind='input'", (user['id'], value)):
                    raise HTTPException(403, '参考素材不属于当前账号，请重新上传')
                optional_image='image' in field and 'enabled' in template[node]['inputs']
                if not value and not (field.startswith('ref_') or alias.startswith('ref_') or optional_image):
                    raise HTTPException(422, '此工作流需要参考图，请先上传')
            elif field=='enabled' and isinstance(template[node]['inputs'].get('enabled'),bool) and node+':image' in image_fields:
                index=image_fields[node+':image'];value=bool(index<len(resolved_images) and resolved_images[index])
            elif (field in ('prompt','text','positive') or alias=='prompt') and not prompt_set:
                value = image_style_prompt(selected_style,body.prompt) if selected_style else body.prompt
                prompt_set = True
            if selected_style and alias=='negative_prompt':
                value=', '.join(x for x in (str(value or ''),negative_style_prompt(selected_style)) if x)
            if not plan.get('duration_key') and (field=='seed' or alias.endswith(':seed')) and type(value) is int:
                value = secrets.randbelow(2**31)
            if field=='aspect_ratio' and body.aspect_ratio in VIDEO_RATIOS:value=body.aspect_ratio
            if field in REFERENCE_STRENGTH_FIELDS and body.reference_strength is not None:value=body.reference_strength
            if alias=='megapixels' and body.megapixels is not None:value=body.megapixels
            if key in image_size:
                value=image_size[key]
            if plan.get('duration_key') and alias in ('param_4','param_5') and (body.aspect_ratio or body.megapixels):
                ratio = body.aspect_ratio or '16:9 (Widescreen)'
                width, height = video_dimensions(ratio, body.megapixels or 0.4)
                value = width if alias == 'param_4' else height
            if plan.get('duration_key') == key:
                value = str(body.seconds) if isinstance(value, str) else body.seconds
            values[alias] = value
            template[node]['inputs'][field] = value
            config.setdefault('formValues', {})[key] = value
        if not prompt_set and not (plan.get('postprocess') or not plan.get('duration_key') and plan.get('reference_required') and any(resolved_images)):
            raise HTTPException(422, '此工作流需要可编辑提示词或已上传的参考素材')
        for key in plan.get('image_slots', []):
            if config.get('enabledParams',{}).get(key):
                continue
            if not resolved_images:
                raise HTTPException(422, '此工作流需要参考图，请先上传')
            if not self.fleet.configured and not self.accounts.rows("SELECT 1 FROM media WHERE user_id=? AND path=? AND kind='input'", (user['id'], resolved_images[0])):
                raise HTTPException(403, '参考图不属于当前账号')
            node, field = key.rsplit(':', 1)
            template[node]['inputs'][field] = resolved_images[0]
            config.setdefault('formValues', {})[key] = resolved_images[0]
        duration = plan.get('duration_key')
        if duration:
            node, field = duration.rsplit(':', 1)
            value = str(body.seconds) if isinstance(template[node]['inputs'][field], str) else body.seconds
            template[node]['inputs'][field] = value
            config['formValues'][duration] = value
            values[config.get('apiNames', {}).get(duration, field)] = value
        seconds = body.seconds if duration else 0
        payload={'workflow_id': plan.get('submit_workflow_id', plan['id']), 'workflow_template': template,
                'input_values': values, 'source': 'api', 'client_id': 'lichtv-' + user['id']}
        if options and not dimensions and delivery_sinks(plan) and (body.aspect_ratio or body.megapixels):
            payload['_lichtv_delivery_size']=video_dimensions(body.aspect_ratio or '16:9 (Widescreen)',body.megapixels or .4)
        if selected_style:
            payload['_lichtv_image_style']=selected_style['name']
        if dependency:payload['_lichtv_dependency']=dependency
        if locked:
            payload['_lichtv_reference_lock']=[ref['id'] for ref in locked.values()]
        return payload, seconds

    @staticmethod
    def apply_image_dimensions(template, config, values, keys, body):
        if not (body.aspect_ratio or body.megapixels):
            return {}
        import math
        source = []
        for key in keys:
            node, field = key.split(':',1)
            source.append(template[node]['inputs'][field])
        ratio = IMAGE_RATIOS[body.aspect_ratio] if body.aspect_ratio else float(source[0])/float(source[1])
        area = 1024*1024*(body.megapixels or 1)
        size = dict(zip(keys, (max(32, round(math.sqrt(area * scale)/32)*32) for scale in (ratio,1/ratio))))
        for key, value in size.items():
            node, field = key.split(':',1)
            if not config['enabledParams'].get(key):
                config['enabledParams'][key] = True
                alias = 'lichtv_image_width' if key == keys[0] else 'lichtv_image_height'
                config.setdefault('apiNames', {})[key] = alias
                config.setdefault('formValues', {})[key] = value
                template[node]['inputs'][field] = value
                values[alias] = value
        return size

    def publish(self, job, result):
        def temporary_preview(value):
            if not isinstance(value, str) or not value.startswith('/api/comfy/view?'):
                return False
            url = urllib.parse.urlsplit(value)
            return urllib.parse.parse_qs(url.query).get('type') == ['temp']

        def transform(value):
            if isinstance(value, list):
                return [transform(item) for item in value if not (
                    temporary_preview(item) or isinstance(item, dict) and temporary_preview(item.get('url'))
                )]
            if isinstance(value, dict):
                return {key: transform(item) for key, item in value.items() if not temporary_preview(item)}
            if isinstance(value, str) and (value.startswith('/output/') or value.startswith('/api/comfy/view')):
                media = self.fleet.register_media(job, value) if job.get('node_id') else self.accounts.media(job['user_id'], value, 'output', job['id'])
                return '/studio-api/accounts/media/' + media['id']
            return value
        return transform(result)

    def reference_value(self, user_id, value):
        return self.canvas.authorized_reference(user_id,value) if self.fleet.configured else self.canvas.resolve_reference(user_id,value)

    def open_media(self, media, headers=None):
        return self.fleet.open_media(media,headers)

    def worker(self):
        self.fleet.work()

    def review(self, job_id, reason):
        with self.accounts.transaction() as db:
            db.execute("UPDATE jobs SET status='review',error=?,updated_at=? WHERE id=?", (reason, time.time(), job_id))


def install(app, root, panel, catalog=None, start_worker=True):
    accounts = Accounts(root)
    runtime = Runtime(accounts, panel, catalog or Path(root) / 'workflow-catalog.json')
    if start_worker:
        runtime.fleet.acquire()
    app.state.accounts, app.state.account_runtime = accounts, runtime
    from studio_text_queue import TextQueue
    app.state.canvas_text_queue = TextQueue()
    app.state.asset_image_queue = TextQueue(label='API 生图')

    def user(request):
        result = accounts.authenticate(request.cookies.get(COOKIE))
        if not result:
            raise HTTPException(401, '请先登录或注册')
        return result

    def admin(request):
        result = user(request)
        if result['role'] != 'admin':
            raise HTTPException(403, '需要管理员权限')
        return result

    @app.middleware('http')
    async def identity(request: Request, call_next):
        if getattr(app.state,'partner_video',None) and request.url.path.startswith('/v1/'):
            return await call_next(request)
        notification = request.url.path in ('/payments/notify/alipay', '/payments/notify/wechatpay')
        public = notification or request.url.path in ('/health', '/version', '/releases', '/accounts/login', '/accounts/register', '/accounts/public')
        identity = accounts.authenticate(request.cookies.get(COOKIE))
        if not public and not request.url.path.startswith('/gateway/') and not identity:
            return JSONResponse({'detail': '请先登录或注册'}, status_code=401)
        if not notification and request.method not in ('GET', 'HEAD', 'OPTIONS'):
            origin = request.headers.get('origin')
            host = request.headers.get('x-forwarded-host') or request.headers.get('host')
            if origin and urllib.parse.urlsplit(origin).netloc != host:
                return JSONResponse({'detail': '请求来源不匹配，请刷新页面'}, status_code=403)
            if not public and (not identity or not hmac.compare_digest(identity['csrf'], request.headers.get('x-lichtv-csrf', ''))):
                return JSONResponse({'detail': '登录状态已变化，请刷新页面'}, status_code=403)
        token = CURRENT_USER.set(identity)
        try:
            response = await call_next(request)
            response.headers['Cache-Control'] = 'no-store'
            response.headers['X-Content-Type-Options'] = 'nosniff'
            return response
        finally:
            CURRENT_USER.reset(token)

    @app.get('/accounts/public')
    def public(request: Request, response: Response):
        if not request.cookies.get(DEVICE_COOKIE):
            device=accounts.wallet.device(None)
            response.set_cookie(DEVICE_COOKIE,device+'.'+accounts.wallet.sign(device),max_age=5*365*86400,
                                httponly=True,secure=request.url.scheme=='https' or request.headers.get('x-forwarded-proto')=='https',
                                samesite='lax',path='/')
        return {'packages': PACKAGES, 'credits_per_second': 2, 'bonus_credits': BONUS, 'bonus_valid_hours': 120,
                'payment_mode': 'online_and_manual' if app.state.payments.providers else 'manual_confirmation',
                'payment_channels': app.state.payments.channels()}

    def session_response(request, account):
        token, csrf = accounts.new_session(account['id'])
        response = JSONResponse({'user': accounts.public(account), 'csrf': csrf})
        secure = (request.headers.get('x-forwarded-proto') or request.url.scheme) == 'https'
        response.set_cookie(COOKIE, token, max_age=SESSION_SECONDS, httponly=True, secure=secure, samesite='lax', path='/')
        return response

    @app.post('/accounts/register')
    def register(body: Credentials, request: Request):
        if not app.state.operations.config().get('registration_open',True):raise HTTPException(403,'当前暂停新用户注册')
        accounts.limit('register:' + (request.headers.get('x-real-ip') or request.client.host), 10, 3600)
        device=accounts.wallet.device(request.cookies.get(DEVICE_COOKIE))
        response=session_response(request, accounts.register(body.username,body.password,device=device,ip=request_ip(request)))
        response.set_cookie(DEVICE_COOKIE,device+'.'+accounts.wallet.sign(device),max_age=5*365*86400,
                            httponly=True,secure=request.url.scheme=='https' or request.headers.get('x-forwarded-proto')=='https',
                            samesite='lax',path='/')
        return response

    @app.post('/accounts/login')
    def login(body: Credentials, request: Request):
        key = body.username.strip().casefold()
        accounts.limit('login:' + key, 20, 900)
        accounts.limit('login-ip:' + (request.headers.get('x-real-ip') or request.client.host), 100, 900)
        found = accounts.rows('SELECT * FROM users WHERE normalized=?', (key,))
        if not found or not password_valid(body.password, found[0]['password']) or found[0]['status'] != 'active':
            raise HTTPException(401, '账号或密码错误，或账号已停用')
        return session_response(request, found[0])

    @app.get('/accounts/me')
    def me(request: Request):
        account = user(request)
        unread=accounts.rows('SELECT count(*) AS n FROM credit_notifications WHERE user_id=? AND read_at IS NULL',
                             (account['id'],))[0]['n']
        return {'user': accounts.public(account), 'csrf': account['csrf'], 'credit_notifications': unread}

    @app.post('/accounts/logout')
    def logout(request: Request):
        with accounts.transaction() as db:
            db.execute('DELETE FROM sessions WHERE token=?', (digest(request.cookies.get(COOKIE, '')),))
        response = JSONResponse({'ok': True})
        response.delete_cookie(COOKIE, path='/')
        return response

    @app.post('/accounts/password')
    def change_password(body: PasswordChange, request: Request):
        account = user(request)
        accounts.limit('password:' + account['id'], 10, 900)
        if not password_valid(body.current_password, account['password']):
            raise HTTPException(401, '当前密码不正确')
        encoded = password_hash(body.new_password)
        with accounts.transaction() as db:
            db.execute('UPDATE users SET password=? WHERE id=?', (encoded, account['id']))
            db.execute('DELETE FROM sessions WHERE user_id=?', (account['id'],))
        response = JSONResponse({'ok': True, 'message': '密码已修改，请重新登录'})
        response.delete_cookie(COOKIE, path='/')
        return response

    @app.get('/accounts/wallet')
    def wallet(request: Request, kind: str|None=None, after: float|None=None, before: float|None=None):
        account = user(request)
        return {'user': accounts.public(account), 'packages': PACKAGES,
                'wallet': accounts.wallet.view(account['id'],account['credits']),
                'ledger': ledger_rows(accounts,owner=account['id'],kind=kind,after=after,before=before),
                'orders': [app.state.payments.public_order(row) for row in accounts.rows('SELECT * FROM orders WHERE user_id=? ORDER BY created_at DESC LIMIT 100', (account['id'],))],
                'payment_channels': app.state.payments.channels()}

    @app.post('/accounts/wallet/notifications/read')
    def read_credit_notifications(request: Request):
        account=user(request)
        with accounts.transaction() as db:
            db.execute('UPDATE credit_notifications SET read_at=? WHERE user_id=? AND read_at IS NULL',
                       (time.time(),account['id']))
        return {'ok':True}

    @app.post('/accounts/orders')
    def create_order(body: OrderInput, request: Request):
        account = user(request)
        package = next((item for item in PACKAGES if item['id'] == body.package_id), None)
        if not package:
            raise HTTPException(422, '套餐不存在')
        accounts.limit('orders:' + account['id'], 20, 3600)
        return app.state.payments.create(account['id'], package, body.channel, body.idempotency_key)

    @app.get('/accounts/admin')
    def dashboard(request: Request):
        actor=user(request)
        if actor['role'] not in READ_ROLES:
            raise HTTPException(403,'没有积分管理权限')
        if actor['role']=='support':
            return {'users':[],'orders':[],'review_jobs':[],'active_jobs':[],'summary':{},'ledger':ledger_rows(accounts)}
        job_stats = {
            row['user_id']: {
                'total': int(row['total'] or 0),
                'running': int(row['running'] or 0),
                'queued': int(row['queued'] or 0),
                'frozen': int(row['frozen'] or 0),
            }
            for row in accounts.rows(
                """SELECT user_id,
                          COUNT(*) AS total,
                          SUM(CASE WHEN status IN ('preparing','submitting','running') THEN 1 ELSE 0 END) AS running,
                          SUM(CASE WHEN status='queued' THEN 1 ELSE 0 END) AS queued,
                          SUM(CASE WHEN status='frozen' THEN 1 ELSE 0 END) AS frozen
                   FROM jobs GROUP BY user_id"""
            )
        }
        users = [
            accounts.public(row) | {'jobs': job_stats.get(row['id'], {'total': 0, 'running': 0, 'queued': 0, 'frozen': 0})}
            for row in accounts.rows(
                'SELECT users.*,EXISTS(SELECT 1 FROM credit_internal WHERE name=users.normalized) AS internal '
                'FROM users ORDER BY created_at DESC'
            )
        ]
        active_jobs = [
            accounts.admin_job_public(row)
            for row in accounts.rows(
                """SELECT j.*, u.username FROM jobs j JOIN users u ON u.id=j.user_id
                   WHERE j.status IN ('preparing','submitting','running','queued','frozen','review')
                   ORDER BY CASE j.status
                       WHEN 'running' THEN 0 WHEN 'submitting' THEN 1 WHEN 'preparing' THEN 2
                       WHEN 'queued' THEN 3 WHEN 'frozen' THEN 4 ELSE 5 END, j.created_at ASC
                   LIMIT 200"""
            )
        ]
        summary = {
            'total_users': len(users),
            'active_users': sum(1 for item in users if item['status'] == 'active'),
            'disabled_users': sum(1 for item in users if item['status'] != 'active'),
            'running_jobs': sum(1 for item in active_jobs if item['status'] in ('preparing', 'submitting', 'running')),
            'queued_jobs': sum(1 for item in active_jobs if item['status'] == 'queued'),
            'frozen_jobs': sum(1 for item in active_jobs if item['status'] == 'frozen'),
        }
        return {'users': users,
                'summary': summary,
                'active_jobs': active_jobs,
                'orders': accounts.rows('SELECT o.*,u.username FROM orders o JOIN users u ON o.user_id=u.id ORDER BY o.created_at DESC LIMIT 200') if actor['role']=='admin' else [],
                'review_jobs': [accounts.job_public(row) for row in accounts.rows("SELECT * FROM jobs WHERE status='review'")] if actor['role']=='admin' else [],
                'ledger': accounts.rows('SELECT l.*,u.username FROM ledger l JOIN users u ON l.user_id=u.id ORDER BY l.id DESC LIMIT 200')}

    @app.post('/accounts/admin/orders/{order_id}/confirm')
    def confirm_order(order_id: str, body: ConfirmInput, request: Request):
        actor = admin(request)
        if not body.verified_received:
            raise HTTPException(422, '必须先核实实际收款')
        accounts.confirm_order(actor, order_id, body.receipt)
        return {'ok': True}

    @app.post('/accounts/admin/users/{user_id}/adjust')
    def adjust(user_id: str, body: Adjustment, request: Request):
        actor = user(request)
        if actor['role'] not in GRANT_ROLES:
            raise HTTPException(403,'没有积分管理权限')
        if not body.confirmed or not body.delta or len(body.reason.strip())<4 or body.delta<0 and body.expires_at:
            raise HTTPException(422,'请核对积分、有效期和实际用途后确认')
        with accounts.transaction() as db:
            if not db.execute('SELECT 1 FROM users WHERE id=?', (user_id,)).fetchone():
                raise HTTPException(404, '账号不存在')
            reference='adjust:'+actor['id']+':'+body.idempotency_key
            fingerprint=digest(json.dumps([user_id,body.delta,body.expires_at,body.reason]))
            old=db.execute('SELECT fingerprint FROM credit_operations WHERE reference=?',(reference,)).fetchone()
            if old:
                if old[0]!=fingerprint:
                    raise HTTPException(409,'调整标识与之前操作不一致')
                return {'ok':True}
            if db.execute('SELECT 1 FROM ledger WHERE reference=?',(reference,)).fetchone():
                raise HTTPException(409,'请使用新的调整标识')
            db.execute('INSERT INTO credit_operations VALUES(?,?)',(reference,fingerprint))
            accounts.wallet.adjust(db,user_id,body.delta,expiration(body.expires_at),body.reason.strip(),
                                   actor['id'],request_ip(request),reference)
        return {'ok': True}

    @app.post('/accounts/admin/users/{user_id}/credits/set')
    def set_user_credits(user_id: str, body: AdminSetCredits, request: Request):
        actor = user(request)
        if actor['role'] not in GRANT_ROLES:
            raise HTTPException(403, '没有积分管理权限')
        reason = body.reason.strip()
        if len(reason) < 2:
            raise HTTPException(422, '请填写配置理由（至少2个字）')
        with accounts.transaction() as db:
            if not db.execute('SELECT 1 FROM users WHERE id=?', (user_id,)).fetchone():
                raise HTTPException(404, '账号不存在')
            reference = 'set:' + actor['id'] + ':' + body.idempotency_key
            fingerprint = digest(json.dumps([user_id, body.target_credits, body.expires_at, reason]))
            old = db.execute('SELECT fingerprint FROM credit_operations WHERE reference=?', (reference,)).fetchone()
            if old:
                if old[0] != fingerprint:
                    raise HTTPException(409, '配置标识与之前操作不一致')
                row = db.execute('SELECT credits FROM users WHERE id=?', (user_id,)).fetchone()
                return {'ok': True, 'credits': row['credits'], 'delta': 0}
            if db.execute('SELECT 1 FROM ledger WHERE reference=?', (reference,)).fetchone():
                raise HTTPException(409, '请使用新的配置标识')
            db.execute('INSERT INTO credit_operations VALUES(?,?)', (reference, fingerprint))
            result = accounts.wallet.set_balance(
                db, user_id, body.target_credits, expiration(body.expires_at), reason,
                actor['id'], request_ip(request), reference,
            )
        return {'ok': True, 'credits': result['balance'], 'delta': result['delta']}

    @app.post('/accounts/admin/users/{user_id}/password')
    def admin_reset_password(user_id: str, body: AdminPasswordReset, request: Request):
        actor = admin(request)
        encoded = password_hash(body.new_password)
        with accounts.transaction() as db:
            target = db.execute('SELECT id, username FROM users WHERE id=?', (user_id,)).fetchone()
            if not target:
                raise HTTPException(404, '账号不存在')
            db.execute('UPDATE users SET password=? WHERE id=?', (encoded, user_id))
            db.execute('DELETE FROM sessions WHERE user_id=?', (user_id,))
            db.execute(
                'INSERT INTO credit_audit(actor,user_id,kind,delta,reason,ip,created_at,alert) VALUES(?,?,?,?,?,?,?,?)',
                (actor['id'], user_id, 'password_reset', 0, '管理员重置登录密码', request_ip(request), time.time(), 0),
            )
        return {'ok': True, 'username': target['username']}

    @app.get('/accounts/admin/users/{user_id}/jobs')
    def admin_user_jobs(user_id: str, request: Request):
        actor = user(request)
        if actor['role'] not in GRANT_ROLES:
            raise HTTPException(403, '需要管理员权限')
        found = accounts.rows(
            'SELECT users.*,EXISTS(SELECT 1 FROM credit_internal WHERE name=users.normalized) AS internal '
            'FROM users WHERE id=?',
            (user_id,),
        )
        if not found:
            raise HTTPException(404, '账号不存在')
        rows = accounts.rows(
            """SELECT j.*, u.username FROM jobs j JOIN users u ON u.id=j.user_id
               WHERE j.user_id=?
               ORDER BY CASE j.status
                   WHEN 'running' THEN 0 WHEN 'submitting' THEN 1 WHEN 'preparing' THEN 2
                   WHEN 'queued' THEN 3 WHEN 'frozen' THEN 4 WHEN 'review' THEN 5 ELSE 6 END,
                   j.created_at DESC
               LIMIT 100""",
            (user_id,),
        )
        return {'user': accounts.public(found[0]), 'items': [accounts.admin_job_public(row) for row in rows]}

    @app.get('/accounts/admin/jobs')
    def admin_list_jobs(request: Request, user_id: str | None = None, status: str | None = None, limit: int = 100):
        actor = user(request)
        if actor['role'] not in GRANT_ROLES:
            raise HTTPException(403, '需要管理员权限')
        where, params = [], []
        if user_id:
            where.append('j.user_id=?')
            params.append(user_id)
        if status:
            where.append('j.status=?')
            params.append(status)
        sql = 'SELECT j.*, u.username FROM jobs j JOIN users u ON u.id=j.user_id'
        if where:
            sql += ' WHERE ' + ' AND '.join(where)
        sql += (
            " ORDER BY CASE j.status WHEN 'running' THEN 0 WHEN 'submitting' THEN 1 WHEN 'preparing' THEN 2 "
            "WHEN 'queued' THEN 3 WHEN 'frozen' THEN 4 WHEN 'review' THEN 5 ELSE 6 END, j.created_at DESC LIMIT ?"
        )
        params.append(max(1, min(limit, 200)))
        return {'items': [accounts.admin_job_public(row) for row in accounts.rows(sql, params)]}

    @app.post('/accounts/admin/jobs/{job_id}/freeze')
    def admin_freeze_job(job_id: str, request: Request, body: AdminJobAction | None = None):
        actor = user(request)
        if actor['role'] not in GRANT_ROLES:
            raise HTTPException(403, '需要管理员权限')
        reason = (body.reason.strip() if body and body.reason.strip() else '管理员已冻结')
        now = time.time()
        with accounts.transaction() as db:
            row = db.execute('SELECT * FROM jobs WHERE id=?', (job_id,)).fetchone()
            if not row:
                raise HTTPException(404, '任务不存在')
            if row['status'] == 'frozen':
                return {'ok': True, 'status': 'frozen', 'mode': 'already_frozen'}
            if row['status'] in ('queued', 'preparing'):
                db.execute(
                    "UPDATE jobs SET status='frozen',node_id=NULL,wait_reason=?,updated_at=? WHERE id=? AND status IN ('queued','preparing')",
                    (reason, now, job_id),
                )
                db.execute(
                    'INSERT INTO credit_audit(actor,user_id,kind,delta,reason,ip,created_at,alert) VALUES(?,?,?,?,?,?,?,?)',
                    (actor['id'], row['user_id'], 'job_freeze', 0, f'冻结任务 {job_id}: {reason}', request_ip(request), now, 0),
                )
                return {'ok': True, 'status': 'frozen', 'mode': 'frozen'}
            if row['status'] in ('submitting', 'running'):
                db.execute(
                    'UPDATE jobs SET cancel_requested=coalesce(cancel_requested,?),wait_reason=?,updated_at=? WHERE id=?',
                    (now, f'{reason}（运行中任务已标记冻结中止，完成后自动退款）', now, job_id),
                )
                db.execute(
                    'INSERT INTO credit_audit(actor,user_id,kind,delta,reason,ip,created_at,alert) VALUES(?,?,?,?,?,?,?,?)',
                    (actor['id'], row['user_id'], 'job_freeze', 0, f'中止运行中任务 {job_id}: {reason}', request_ip(request), now, 0),
                )
                return {'ok': True, 'status': row['status'], 'mode': 'cancel_requested',
                        'message': '任务已在GPU执行中，已标记管理员冻结中止，结束后将自动取消并退回积分'}
            raise HTTPException(409, '仅可冻结排队中或执行中的任务')

    @app.post('/accounts/admin/jobs/{job_id}/unfreeze')
    def admin_unfreeze_job(job_id: str, request: Request):
        actor = user(request)
        if actor['role'] not in GRANT_ROLES:
            raise HTTPException(403, '需要管理员权限')
        now = time.time()
        with accounts.transaction() as db:
            row = db.execute('SELECT * FROM jobs WHERE id=?', (job_id,)).fetchone()
            if not row:
                raise HTTPException(404, '任务不存在')
            if row['status'] != 'frozen':
                raise HTTPException(409, '该任务当前未处于冻结状态')
            db.execute(
                "UPDATE jobs SET status='queued',wait_reason=NULL,retry_after=0,updated_at=? WHERE id=? AND status='frozen'",
                (now, job_id),
            )
            db.execute(
                'INSERT INTO credit_audit(actor,user_id,kind,delta,reason,ip,created_at,alert) VALUES(?,?,?,?,?,?,?,?)',
                (actor['id'], row['user_id'], 'job_unfreeze', 0, f'解冻任务 {job_id}', request_ip(request), now, 0),
            )
        runtime.wake.set()
        return {'ok': True, 'status': 'queued'}

    @app.post('/accounts/admin/jobs/{job_id}/cancel')
    def admin_cancel_job(job_id: str, request: Request):
        actor = user(request)
        if actor['role'] not in GRANT_ROLES:
            raise HTTPException(403, '需要管理员权限')
        now = time.time()
        with accounts.transaction() as db:
            row = db.execute('SELECT * FROM jobs WHERE id=?', (job_id,)).fetchone()
            if not row:
                raise HTTPException(404, '任务不存在')
            if row['status'] == 'cancelled':
                return {'ok': True, 'released': True}
            if row['status'] in ('queued', 'frozen', 'preparing'):
                accounts.change(db, row['user_id'], row['cost'], 'refund', 'refund:' + job_id, '管理员取消任务，积分已退回', actor['id'])
                db.execute("UPDATE jobs SET status='cancelled',node_id=NULL,wait_reason='管理员已取消',updated_at=? WHERE id=?", (now, job_id))
                return {'ok': True, 'released': True}
            if row['status'] in ('submitting', 'running'):
                db.execute("UPDATE jobs SET cancel_requested=coalesce(cancel_requested,?),wait_reason='管理员正在取消',updated_at=? WHERE id=?", (now, now, job_id))
                return {'ok': True, 'released': False}
            raise HTTPException(409, '已结束的任务无法取消')

    @app.post('/accounts/admin/users/{user_id}/jobs/freeze')
    def admin_freeze_user_jobs(user_id: str, request: Request, body: AdminJobAction | None = None):
        actor = user(request)
        if actor['role'] not in GRANT_ROLES:
            raise HTTPException(403, '需要管理员权限')
        reason = (body.reason.strip() if body and body.reason.strip() else '管理员已冻结该账号任务')
        now = time.time()
        with accounts.transaction() as db:
            if not db.execute('SELECT 1 FROM users WHERE id=?', (user_id,)).fetchone():
                raise HTTPException(404, '账号不存在')
            frozen = db.execute(
                "UPDATE jobs SET status='frozen',node_id=NULL,wait_reason=?,updated_at=? WHERE user_id=? AND status IN ('queued','preparing')",
                (reason, now, user_id),
            ).rowcount
            stopping = db.execute(
                'UPDATE jobs SET cancel_requested=coalesce(cancel_requested,?),wait_reason=?,updated_at=? WHERE user_id=? AND status IN (\'submitting\',\'running\')',
                (now, f'{reason}（运行中任务已标记冻结中止）', now, user_id),
            ).rowcount
            db.execute(
                'INSERT INTO credit_audit(actor,user_id,kind,delta,reason,ip,created_at,alert) VALUES(?,?,?,?,?,?,?,?)',
                (actor['id'], user_id, 'job_freeze_all', 0, f'批量冻结任务（冻结 {frozen}，中止中 {stopping}）: {reason}', request_ip(request), now, 0),
            )
        return {'ok': True, 'frozen': frozen, 'stopping': stopping}

    @app.post('/accounts/admin/users/{user_id}/jobs/unfreeze')
    def admin_unfreeze_user_jobs(user_id: str, request: Request):
        actor = user(request)
        if actor['role'] not in GRANT_ROLES:
            raise HTTPException(403, '需要管理员权限')
        now = time.time()
        with accounts.transaction() as db:
            if not db.execute('SELECT 1 FROM users WHERE id=?', (user_id,)).fetchone():
                raise HTTPException(404, '账号不存在')
            unfrozen = db.execute(
                "UPDATE jobs SET status='queued',wait_reason=NULL,retry_after=0,updated_at=? WHERE user_id=? AND status='frozen'",
                (now, user_id),
            ).rowcount
            db.execute(
                'INSERT INTO credit_audit(actor,user_id,kind,delta,reason,ip,created_at,alert) VALUES(?,?,?,?,?,?,?,?)',
                (actor['id'], user_id, 'job_unfreeze_all', 0, f'批量解冻任务（解冻 {unfrozen}）', request_ip(request), now, 0),
            )
        if unfrozen:
            runtime.wake.set()
        return {'ok': True, 'unfrozen': unfrozen}

    @app.post('/accounts/admin/users/{user_id}/status')
    def status(user_id: str, body: StatusInput, request: Request):
        actor = admin(request)
        if actor['id'] == user_id or body.status not in ('active', 'disabled'):
            raise HTTPException(422, '不能停用当前管理员；状态只能是active或disabled')
        with accounts.transaction() as db:
            if not db.execute("UPDATE users SET status=? WHERE id=? AND role='member' RETURNING id", (body.status, user_id)).fetchone():
                raise HTTPException(404, '普通账号不存在')
            if body.status == 'disabled':
                db.execute('DELETE FROM sessions WHERE user_id=?', (user_id,))
                for job in db.execute("SELECT * FROM jobs WHERE user_id=? AND status IN ('queued','frozen')", (user_id,)).fetchall():
                    accounts.change(db, user_id, job['cost'], 'refund', 'refund:' + job['id'], '账号停用，未开始任务取消')
                    db.execute("UPDATE jobs SET status='cancelled',updated_at=? WHERE id=?", (time.time(), job['id']))
        return {'ok': True}

    @app.get('/accounts/video-workflows')
    def video_workflows(request: Request):
        user(request)
        from studio_asset_pipeline import native_video_registry
        return {'items':native_video_registry(runtime)}

    @app.get('/accounts/workflows')
    def workflows(request: Request):
        user(request)
        from studio_asset_pipeline import workflow_details
        return {'items':workflow_details(runtime)}

    @app.post('/accounts/jobs')
    def generate(body: Generation, request: Request):
        account = user(request)
        payload, seconds = runtime.prepare(body, account)
        job = accounts.create_job(account, body.model_dump(), payload, seconds)
        if body.style_id:
            app.state.creative_library.recent_style(account['id'],body.style_id)
        runtime.wake.set()
        return job

    @app.get('/accounts/jobs')
    def jobs(request: Request):
        account = user(request)
        items = [accounts.job_public(row) for row in accounts.rows('SELECT * FROM jobs WHERE user_id=? AND hidden_at IS NULL ORDER BY created_at DESC LIMIT 100', (account['id'],))]
        runtime.fleet.queue_details(items)
        return {'items': items, 'user_concurrency': runtime.fleet.user_concurrency,
                'queue_size': accounts.rows("SELECT count(*) AS n FROM jobs WHERE status IN ('queued','preparing','running','submitting','review')")[0]['n']}

    @app.get('/accounts/jobs/{job_id}')
    def job_status(job_id: str, request: Request):
        rows = accounts.rows('SELECT * FROM jobs WHERE id=? AND user_id=?', (job_id, user(request)['id']))
        if not rows:
            raise HTTPException(404, '任务不存在')
        job = accounts.job_public(rows[0])
        runtime.fleet.queue_details([job])
        return job

    @app.post('/accounts/jobs/{job_id}/cancel')
    def cancel(job_id: str, request: Request):
        account = user(request)
        with accounts.transaction() as db:
            row = db.execute('SELECT * FROM jobs WHERE id=? AND user_id=?', (job_id, account['id'])).fetchone()
            if not row:
                raise HTTPException(404, '任务不存在')
            if row['status'] == 'cancelled':
                return {'ok': True}
            if row['status'] in ('submitting','running') and row['seconds']==0:
                db.execute('UPDATE jobs SET cancel_requested=coalesce(cancel_requested,?) WHERE id=?',(time.time(),job_id))
                return {'ok':True,'released':False}
            if row['status'] not in ('queued','preparing'):
                raise HTTPException(409, '当前任务不能取消，请核对来源节点状态')
            accounts.change(db, account['id'], row['cost'], 'refund', 'refund:' + job_id, '排队任务取消')
            db.execute("UPDATE jobs SET status='cancelled',updated_at=? WHERE id=?", (time.time(), job_id))
        return {'ok': True,'released':True}

    @app.post('/accounts/admin/jobs/{job_id}/resolve')
    async def resolve(job_id: str, request: Request):
        admin(request)
        body = await request.json()
        rows = accounts.rows("SELECT * FROM jobs WHERE id=? AND status='review'", (job_id,))
        if not rows:
            raise HTTPException(409, '该任务不处于待核对状态')
        if body.get('prompt_id') and re.fullmatch(r'[\w-]{16,80}', body['prompt_id']):
            with accounts.transaction() as db:
                db.execute("UPDATE jobs SET status='running',prompt_id=?,error=NULL,poll_failed_at=NULL,updated_at=? WHERE id=? AND status='review'", (body['prompt_id'], time.time(), job_id))
        elif body.get('confirmed_not_running') is True:
            accounts.finish(job_id, False, error='管理员核实未执行，积分已退回')
        else:
            raise HTTPException(422, '请提供GPU任务号，或核实任务没有运行后退款')
        return {'ok': True}

    @app.post('/accounts/upload')
    async def upload(request: Request, file: UploadFile = File(...)):
        account = user(request)
        return app.state.canvas.upload(account['id'],file.filename,await file.read(20*1024*1024+1))

    @app.get('/accounts/media/{media_id}')
    def download_media(media_id: str, request: Request):
        account = user(request)
        rows = accounts.rows("SELECT * FROM media WHERE id=? AND user_id=? AND kind='output'", (media_id, account['id']))
        if not rows:
            raise HTTPException(404, '文件不存在')
        try:
            response = runtime.open_media(rows[0],headers={key: request.headers[key] for key in ('range',) if key in request.headers})
        except Exception:
            raise HTTPException(502, '文件读取失败，请检查GPU连接') from None
        def chunks():
            try:
                while block := response.read(256 * 1024):
                    yield block
            finally:
                response.close()
        headers = {key: response.headers[key] for key in ('Content-Length', 'Content-Range', 'Accept-Ranges') if response.headers.get(key)}
        return StreamingResponse(chunks(), status_code=response.status, media_type=response.headers.get('Content-Type', 'application/octet-stream'), headers=headers)

    @app.api_route('/gateway/{path:path}', methods=['GET', 'POST', 'PUT', 'DELETE', 'PATCH', 'HEAD'])
    async def gateway(path: str, request: Request):
        # This is the only public bridge to the original panel. Graph submission,
        # concurrent/mirror APIs and raw Comfy prompt endpoints are never exposed.
        path = '/' + path
        if request.method=='GET' and path=='/api/health':
            return {'success':True,'status':'ok'}
        if request.method in ('GET','PUT') and path.startswith('/api/h3-canvas/'):
            account=user(request)
            key=urllib.parse.unquote(path.removeprefix('/api/h3-canvas/'))
            if request.method=='PUT':
                raw=await request.body()
                if len(raw)>16*1024*1024:raise HTTPException(413,'画布数据过大')
                return app.state.canvas.put(account['id'],key,json.loads(raw),request.headers.get('x-lichtv-canvas-revision'))
            return app.state.canvas.files(account['id'],str(request.base_url).rstrip('/')).get(key)
        if request.method=='POST' and path=='/api/comfy/upload/file':
            account=user(request)
            form=await request.form();file=form.get('file')
            if not hasattr(file,'read'):raise HTTPException(422,'请选择参考图片')
            return app.state.canvas.upload(account['id'],file.filename,await file.read(20*1024*1024+1))
        if request.method == 'POST' and path == '/api/workflow/generate':
            account = user(request)
            body = await request.json()
            if set(body) - {'workflow_id', 'input_values', 'source', 'client_id', 'idempotency_key', 'canvas_context'}:
                raise HTTPException(422, '不接受客户端工作流模板，请使用服务端预设')
            plan = next((item for item in runtime.catalog if item['id'] == body.get('workflow_id')), None)
            if not plan:
                raise HTTPException(422, '工作流未开放')
            values = body.get('input_values') or {}
            if not isinstance(values, dict):
                raise HTTPException(422, '工作流参数必须为对象')
            config = plan['workflow_template']['_api_config']
            allowed = {config.get('apiNames', {}).get(key, key) for key, on in config['enabledParams'].items() if on}
            if set(values) - allowed:
                raise HTTPException(422, '包含未开放的工作流参数')
            prompt, image, seconds = '', None, 5
            images={}
            options = {}
            for key, enabled in config['enabledParams'].items():
                if not enabled:
                    continue
                field = key.rsplit(':', 1)[1]
                alias = config.get('apiNames', {}).get(key, key)
                if alias not in values:
                    continue
                if (field in ('prompt', 'text', 'positive') or alias=='prompt') and not prompt:
                    prompt = values[alias]
                if field.startswith('ref_image_') or field == 'image':
                    if values[alias]:
                        match=re.fullmatch(r'ref_image_(\d+)',alias)
                        images[int(match[1]) if match else 0]=values[alias]
                        image=values[alias] if image is None else image
                if field in ('aspect_ratio', 'megapixels'):
                    options[field] = values[alias]
                if key == plan.get('duration_key'):
                    seconds = values[alias]
            if plan.get('duration_key') and 'param_4' in values and 'param_5' in values:
                try:
                    width, height = float(values['param_4']), float(values['param_5'])
                    ratio = width / height
                    options['aspect_ratio'] = min(VIDEO_RATIOS, key=lambda key: abs(VIDEO_RATIOS[key]-ratio))
                    if video_qualities(plan):
                        options['megapixels'] = min(VIDEO_QUALITIES, key=lambda quality: abs(width*height - 1024*1024*quality))
                except (TypeError,ValueError,ZeroDivisionError):raise HTTPException(422,'画幅参数不正确') from None
            try:
                context=body.get('canvas_context') or {}
                if not isinstance(context,dict) or set(context)-{'project_id','scene_id','script_id','asset_key','skip_continuity'}:raise HTTPException(422,'画布关联格式不正确')
                model = Generation(workflow_id=plan['id'], prompt=prompt, image=image, images=[images.get(index,'') for index in range(max(images,default=-1)+1)], seconds=seconds, **options, **context,
                                   idempotency_key=body.get('idempotency_key') or body.get('client_id') or secrets.token_hex(16))
            except ValueError:
                raise HTTPException(422, '请检查提示词、秒数与参考图') from None
            payload, seconds = runtime.prepare(model, account)
            job = accounts.create_job(account, model.model_dump(), payload, seconds)
            runtime.wake.set()
            return {'success':True,'prompt_id': job['id'], 'metered': True, 'cost': job['cost']}
        if request.method != 'GET':
            raise HTTPException(403, '请使用积分生成入口，旧任务写入接口已关闭')
        if path == '/config.json':
            return {'appName':'LichTV','qqGroups':[],'pages':{'zealman-h3canvas':True},'defaultPage':'system-management'}
        if path == '/api/comfy/status':
            try:
                result = await asyncio.to_thread(runtime.upstream, path, None, 4)
                return {'running': bool(result.get('running'))}
            except Exception:
                return {'running': False}
        account = user(request)
        if path == '/api/workflow/result':
            job_id = request.query_params.get('prompt_id')
            rows = accounts.rows('SELECT * FROM jobs WHERE id=? AND user_id=?', (job_id, account['id']))
            if not rows:
                raise HTTPException(404, '任务不存在')
            job = rows[0]
            if job['status'] == 'done':
                return json.loads(job['result'])
            if job['status'] in ('failed', 'cancelled'):
                return {'pending': False, 'error': job['error'] or '任务已取消'}
            return {'pending': True, 'status': job['status']}
        if path=='/api/h3-canvas':
            files, revision = app.state.canvas.files(account['id'], str(request.base_url).rstrip('/'), with_revision=True)
            return {'success':True,'files':files,'canvas_revision':revision}
        if path=='/api/concurrent/input-assets':
            return {'success':True,'assets':app.state.canvas.assets(account['id']) if request.query_params.get('type','image')=='image' else []}
        if path=='/api/comfy/view':
            filename=request.query_params.get('filename','')
            asset=app.state.canvas.asset(account['id'],filename)
            return FileResponse(asset['local_file'],media_type='image/png') if asset.get('local_file') else Response(app.state.canvas.bytes(asset),media_type='image/png')
        if path in ('/api/comfy/proxy/queue','/api/comfy/queue-status'):
            rows=accounts.rows("SELECT id,status FROM jobs WHERE user_id=? AND status IN ('queued','preparing','running','submitting','review')",(account['id'],))
            return {'success':True,'busy':bool(rows),'queue_running':[[0,row['id']] for row in rows if row['status']!='queued'],'queue_pending':[[index,row['id']] for index,row in enumerate(rows) if row['status']=='queued']}
        if path=='/api/comfy/proxy/history':
            job_id=request.query_params.get('prompt_id')
            rows=accounts.rows('SELECT * FROM jobs WHERE id=? AND user_id=?',(job_id,account['id']))
            if not rows:return {}
            job=rows[0]
            return {job_id:{'status':{'completed':job['status'] in ('done','failed','cancelled'),'status_str':'error' if job['status'] in ('failed','cancelled') else 'success' if job['status']=='done' else 'running','messages':[]},'outputs':{}}}
        if path=='/api/tasks/stats':
            rows=accounts.rows('SELECT status,COUNT(*) AS count FROM jobs WHERE user_id=? GROUP BY status',(account['id'],))
            return {'success':True,'stats':{'total':sum(row['count'] for row in rows),'byStatus':{row['status']:row['count'] for row in rows},'bySource':{}}}
        if path.startswith('/api/tasks/'):
            job_id=path.removeprefix('/api/tasks/')
            rows=accounts.rows('SELECT * FROM jobs WHERE id=? AND user_id=?',(job_id,account['id']))
            return {'success':True,'task':None if not rows else {'id':job_id,'prompt_id':job_id,'status':rows[0]['status'],'progress':0}}
        if path=='/api/gpu/info':
            try:
                raw = await asyncio.to_thread(runtime.upstream, path, None, 4)
                return {key:raw.get(key) for key in ('gpuName','isRTX5090','gpuSeries','estimatedTime','hasGPU','detectFailed')}
            except Exception:return {'gpuName':'','hasGPU':False,'detectFailed':True}
        if path=='/api/comfy/proxy/system_stats':return {'devices':[]}
        if path=='/api/comfy/version':return {'version':'unknown'}
        if path == '/api/workflow/list':
            return {'success':True,'workflows': [{'id': item['id'], 'name': item['id'], 'category': item['category']} for item in runtime.catalog]}
        if path.startswith('/api/workflow/config/'):
            workflow_id = urllib.parse.unquote(path.removeprefix('/api/workflow/config/'))
            plan = next((item for item in runtime.catalog if item['id'] == workflow_id), None)
            if plan:
                return {'api_config': plan['workflow_template']['_api_config'] | {'formValues': {}}, 'requires_metered_queue': True}
        if path in ('/api/tasks', '/api/images'):
            return {'items': []}
        raise HTTPException(403, '该接口未向用户开放，请使用账号内的创作入口')

    from studio_canvas import install as install_canvas
    install_canvas(app,accounts,runtime,user)
    from studio_story import install as install_story
    install_story(app,accounts,runtime,user)
    from studio_library import install as install_library
    install_library(app,accounts,runtime,user)
    from studio_release import install as install_release
    install_release(app)
    from studio_director import install as install_director
    install_director(app,accounts,runtime,user)
    from studio_operations import install as install_operations
    install_operations(app,accounts,runtime,user)
    from studio_gpu_pool import install as install_gpu_pool
    install_gpu_pool(app,runtime,user)
    from studio_asset_pipeline import install as install_asset_pipeline
    install_asset_pipeline(app,accounts,runtime,user)
    from studio_node_canvas import install as install_node_canvas
    install_node_canvas(app,accounts,runtime,user)
    from studio_image_jobs import install as install_image_jobs
    install_image_jobs(app,accounts,runtime,user)
    from studio_runs import install as install_runs
    install_runs(app,accounts,runtime,user,start_worker)

    from studio_payments import install as install_payments
    install_payments(app, accounts, user, admin, start_worker=start_worker)
    from studio_wallet import install as install_wallet
    install_wallet(app,accounts,user,admin,runtime,start_worker)
    from studio_partner_video import install as install_partner_video
    install_partner_video(app,accounts,runtime,start_worker)

    if start_worker:
        @app.on_event('startup')
        def start():
            runtime.fleet.start()

        @app.on_event('shutdown')
        def stop():
            runtime.stop.set()
            runtime.wake.set()
    return accounts


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Bootstrap one operator account (excluded from registration gifts).')
    parser.add_argument('--data-dir', type=Path, required=True)
    parser.add_argument('--username', default='admin')
    parser.add_argument('--credential-file', type=Path, required=True)
    args = parser.parse_args()
    accounts = Accounts(args.data_dir)
    if accounts.rows("SELECT 1 FROM users WHERE role='admin'"):
        raise SystemExit('An administrator already exists; no changes made')
    password = secrets.token_urlsafe(18)
    account = accounts.register(args.username, password, admin=True)
    args.credential_file.write_text(json.dumps({'username': args.username, 'password': password, 'user_id': account['id']}, indent=2))
    args.credential_file.chmod(0o600)
    print('Administrator created. Credentials written to the private file.')
