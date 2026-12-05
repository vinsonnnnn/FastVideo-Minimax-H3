"""Versioned customer video API hosted alongside the existing Studio scheduler."""
import hashlib
import io
import json
import logging
import re
import time
from contextlib import closing
from datetime import datetime, timezone
from typing import Annotated, Any, Literal

from fastapi import APIRouter, FastAPI, File, Form, Header, Query, Request, Response, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from PIL import Image
from pydantic import BaseModel, ValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException

from studio_partner_config import JobInput, PURPOSES, callback_origin, canonical, load_settings, validate_params
from studio_partner_store import (
    SCHEMA, PartnerError, audit, authenticate, cursor_decode,
    cursor_encode, digest, encoded, event, finish, ledger, mac, quota, rate_limit, timestamp, token,
)

LOG = logging.getLogger('lichtv.partner')
MAX_IMAGE = 20*1024*1024
MAX_JSON = 1024*1024
MAX_UPLOAD_BODY = 25*1024*1024
Status = Literal['queued','running','succeeded','failed','cancelled']


class FieldError(BaseModel):
    field: str
    reason: str


class ErrorDetail(BaseModel):
    code: str
    message: str
    request_id: str
    details: list[FieldError]


class ErrorEnvelope(BaseModel):
    error: ErrorDetail


class Accepted(BaseModel):
    object: Literal['video_job']
    task_id: str
    status: Literal['queued']
    workflow_type: str
    poll_after_seconds: int
    estimated_wait_seconds: int | None
    created_at: str


class AssetView(BaseModel):
    object: Literal['asset']
    asset_id: str
    purpose: str
    mime_type: str
    size: int
    width: int
    height: int
    sha256: str
    created_at: str
    expires_at: str


class JobResult(BaseModel):
    video_url: str | None
    expires_at: str | None
    duration: float
    width: int
    height: int
    fps: float
    has_audio: bool
    cover_url: str | None
    file_size: int


class JobRequestEcho(BaseModel):
    duration: int
    aspect_ratio: str
    resolution: str
    reference_asset_ids: list[str]
    metadata: dict[str,Any]


class JobError(BaseModel):
    code: str
    message: str
    detail: str | None


class JobUsage(BaseModel):
    credits: int
    duration_seconds: float


class JobView(BaseModel):
    object: Literal['video_job']
    task_id: str
    status: Status
    workflow_type: str
    progress: int
    created_at: str
    started_at: str | None
    finished_at: str | None
    request: JobRequestEcho
    result: JobResult | None
    error: JobError | None
    usage: JobUsage
    attempts: int


class JobList(BaseModel):
    object: Literal['list']
    data: list[JobView]
    has_more: bool
    next_cursor: str | None


class WorkflowReference(BaseModel):
    min: int
    max: int
    required: bool
    roles: list[str]


class WorkflowView(BaseModel):
    code: str
    name: str
    enabled: bool
    reference: WorkflowReference
    durations: list[int]
    aspect_ratios: list[str]
    resolutions: list[str]
    workflow_params_schema: dict
    estimated_queue_seconds: int | None


class WorkflowList(BaseModel):
    object: Literal['list']
    data: list[WorkflowView]


class CancelView(BaseModel):
    task_id: str
    status: Literal['cancelled','cancelling']


def first_error(error):
    item=error.errors()[0]
    place='.'.join(map(str,item['loc'])).removeprefix('body.') or 'body'
    return PartnerError('INVALID_ARGUMENT',place,item['msg'])


def parse_date(value, field):
    if value is None:
        return None
    try:
        date=datetime.fromisoformat(value.replace('Z','+00:00'))
        if date.tzinfo is None:
            raise ValueError()
        return date.timestamp()
    except (ValueError,OverflowError):
        raise PartnerError('INVALID_ARGUMENT',field,'expected ISO 8601 timestamp with timezone') from None


def asset_view(row):
    return dict(object='asset',asset_id=row['id'],purpose=row['purpose'],mime_type=row['mime_type'],
                size=row['size_bytes'],width=row['width'],height=row['height'],sha256=row['sha256'],
                created_at=timestamp(row['created_at']),expires_at=timestamp(row['expires_at']))


def owned_asset(db, tenant, identifier, now):
    row=db.execute('SELECT * FROM partner_assets WHERE tenant_id=? AND id=?',(tenant,identifier)).fetchone()
    if not row:
        raise PartnerError('NOT_FOUND')
    if row['deleted_at'] or row['expires_at']<=now:
        raise PartnerError('ASSET_EXPIRED')
    return row


def result_from(job, settings, now=None):
    if not job['result']:
        return None
    now=time.time() if now is None else now
    result=json.loads(job['result'])
    retained_until=job['finished_at']+settings.retention_days*86400
    expires=min(int(retained_until),int(now)+settings.result_ttl_seconds)
    links={}
    for kind, field in (('video','video_url'),('cover','cover_url')):
        path=f"/v1/media/{job['id']}/{kind}"
        signature=mac(settings.secret,f"media:{job['tenant_id']}:{path}:{expires}")
        links[field]=f'{settings.public_base_url}{path}?expires={expires}&signature={signature}' if expires>now else None
    return result|links|{'expires_at':timestamp(expires)}


class PartnerVideo:
    def __init__(self, accounts, runtime, settings):
        self.accounts, self.runtime, self.settings = accounts, runtime, settings
        self.folder=accounts.root/'partner-results'
        self.folder.mkdir(mode=0o700,exist_ok=True)
        with closing(accounts.connect()) as db:
            db.executescript(SCHEMA)

    def profile_ready(self, profile):
        from studio_asset_pipeline import image_capacity
        from studio_accounts import video_qualities
        plans={p['id']:p for p in self.runtime.catalog if p.get('duration_key')}
        pairs=[]
        if not profile.reference.min:
            pairs.append((profile.text_workflow,0))
        if profile.reference.max:
            pairs.append((profile.reference_workflow,profile.reference.max))
        allowed=getattr(self.runtime,'operations',None)
        enabled=allowed.config().get('enabled_workflows') if allowed else None
        for key,count in pairs:
            plan=plans.get(key)
            if not plan or enabled is not None and key not in enabled:
                return False
            if (count and image_capacity(plan)<count or not count and plan.get('reference_required')
                    or not set(profile.resolutions.values())<=set(video_qualities(plan))):
                return False
        return True

    def choose_profile(self, code, tenant):
        allowed=json.loads(tenant['workflows'])
        profile=self.settings.workflows.get(code)
        if not profile or not profile.enabled:
            raise PartnerError('INVALID_ARGUMENT','workflow_type','unknown or disabled')
        if allowed and code not in allowed:
            raise PartnerError('FORBIDDEN_WORKFLOW')
        return profile

    def upload(self, tenant, file, purpose, hint):
        if purpose not in PURPOSES:
            raise PartnerError('INVALID_ARGUMENT','purpose','allowed: '+', '.join(PURPOSES))
        if hint is not None:
            self.choose_profile(hint,tenant)
        raw=file.file.read(MAX_IMAGE+1)
        if len(raw)>MAX_IMAGE:
            raise PartnerError('PAYLOAD_TOO_LARGE','file','max_bytes=20971520')
        try:
            with Image.open(io.BytesIO(raw),formats=('PNG','JPEG','WEBP')) as image:
                width,height=image.size
                mime={'PNG':'image/png','JPEG':'image/jpeg','WEBP':'image/webp'}[image.format]
                if width*height>20_000_000 or getattr(image,'n_frames',1)!=1:
                    raise ValueError()
                image.verify()
        except (ValueError, OSError, SyntaxError, Image.DecompressionBombError):
            raise PartnerError('ASSET_TYPE_UNSUPPORTED','file','unsupported or invalid image') from None
        try:
            stored=self.runtime.canvas.upload(tenant['owner_id'],file.filename,raw)
        except StarletteHTTPException as error:
            raise PartnerError('ASSET_TYPE_UNSUPPORTED','file','image failed validation') from error
        identifier,now=token('asset'),time.time()
        with self.accounts.transaction() as db:
            db.execute('INSERT INTO partner_assets VALUES(?,?,?,?,?,?,?,?,?,?,?,NULL)',
                       (identifier,tenant['id'],stored['asset_id'],purpose,mime,len(raw),width,height,
                        hashlib.sha256(raw).hexdigest(),now,now+self.settings.retention_days*86400))
            row=owned_asset(db,tenant['id'],identifier,now)
        return asset_view(row)

    def owned_job(self, tenant, task):
        rows=self.accounts.rows('SELECT * FROM partner_jobs WHERE tenant_id=? AND id=?',(tenant,task))
        if not rows:
            raise PartnerError('NOT_FOUND')
        return rows[0]

    def accepted(self, job, estimate=None):
        return dict(object='video_job',task_id=job['id'],status='queued',workflow_type=job['workflow_type'],
                    poll_after_seconds=self.settings.poll_after_seconds,estimated_wait_seconds=estimate,
                    created_at=timestamp(job['created_at']))

    def estimates(self, db, code):
        count=db.execute("SELECT count(*) FROM partner_jobs WHERE workflow_type=? AND status IN ('queued','running')",
                         (code,)).fetchone()[0]
        completed=db.execute("""SELECT finished_at-started_at FROM partner_jobs WHERE workflow_type=?
                                AND status='succeeded' ORDER BY finished_at DESC LIMIT 20""",(code,)).fetchall()
        if count==0:
            return 0
        if len(completed)<3:
            return None
        from statistics import median
        return round(count*median(x[0] for x in completed))

    def submit(self, tenant, raw, idem, request_id):
        if not re.fullmatch(r'[!-~]{16,128}',idem or ''):
            raise PartnerError('INVALID_ARGUMENT','Idempotency-Key','expected 16–128 printable ASCII characters')
        try:
            fingerprint=digest(encoded(canonical(raw)))
        except (ValueError,TypeError,RecursionError):
            raise PartnerError('INVALID_ARGUMENT','body','invalid JSON value') from None
        now=time.time()
        code=raw.get('workflow_type') if isinstance(raw,dict) else None
        with self.accounts.transaction() as db:
            previous=db.execute('SELECT * FROM partner_idempotency WHERE tenant_id=? AND idem=? AND expires_at>?',
                                (tenant['id'],idem,now)).fetchone()
            if previous:
                if previous['fingerprint']!=fingerprint:
                    raise PartnerError('IDEMPOTENCY_CONFLICT')
                job=db.execute('SELECT * FROM partner_jobs WHERE id=? AND tenant_id=?',
                               (previous['task_id'],tenant['id'])).fetchone()
                return self.accepted(job),True
            profile=self.choose_profile(code,tenant) if isinstance(code,str) else None
            try:
                body=JobInput.model_validate(raw)
            except ValidationError as error:
                raise first_error(error) from None
            if not profile:
                raise PartnerError('INVALID_ARGUMENT','workflow_type','unknown or disabled')
            request=body.model_dump()
            count=len(body.reference_asset_ids)
            if not count and profile.reference.min:
                raise PartnerError('REFERENCE_REQUIRED','reference_asset_ids',f'min_items={profile.reference.min}')
            if not profile.reference.min<=count<=profile.reference.max:
                raise PartnerError('REFERENCE_COUNT_INVALID','reference_asset_ids',
                                   f'allowed: {profile.reference.min}..{profile.reference.max}')
            for ref in body.reference_asset_ids:
                owned_asset(db,tenant['id'],ref,now)
            for field, options in (('duration',profile.durations),('aspect_ratio',profile.aspect_ratios),
                                   ('resolution',profile.resolutions)):
                if request[field] is None:
                    request[field]=profile.defaults[field]
                if request[field] not in options:
                    raise PartnerError('UNSUPPORTED_ENUM',field,'allowed: '+', '.join(map(str,options)))
            validate_params(profile.workflow_params_schema,body.workflow_params)
            if any(int(item['speaker'][1:])>count for item in body.workflow_params.get('dialogue',[])):
                raise PartnerError('INVALID_ARGUMENT','workflow_params.dialogue','speaker must reference an uploaded image')
            if body.callback_url:
                try:
                    callback_origin(body.callback_url)
                except ValueError:
                    raise PartnerError('INVALID_ARGUMENT','callback_url','expected an approved HTTPS destination') from None
                if not db.execute('SELECT 1 FROM partner_callbacks WHERE tenant_id=? AND url=?',
                                  (tenant['id'],body.callback_url)).fetchone():
                    raise PartnerError('INVALID_ARGUMENT','callback_url','destination has not been registered')
            content=' '.join((body.prompt,body.negative_prompt or '',
                              ' '.join(item['line'] for item in body.workflow_params.get('dialogue',[]))))
            if any(t.strip().casefold() in content.casefold() for t in self.settings.content_blocklist if t.strip()):
                raise PartnerError('CONTENT_REJECTED','prompt','content policy')
            if not self.profile_ready(profile):
                raise PartnerError('UPSTREAM_UNAVAILABLE',retry=15)
            workflow=profile.reference_workflow if count else profile.text_workflow
            if body.seed is not None:
                from studio_partner_runner import seed_keys
                plan=next(p for p in self.runtime.catalog if p['id']==workflow)
                if not seed_keys(plan['workflow_template']):
                    raise PartnerError('INVALID_ARGUMENT','seed','the selected engine has no controllable seed')
            period,remaining=quota(db,tenant,now)
            if remaining==0:
                raise PartnerError('QUOTA_EXCEEDED')
            in_flight=db.execute("""SELECT count(*) FROM partner_jobs WHERE tenant_id=? AND workflow_type=?
                                 AND status IN ('queued','running')""",(tenant['id'],code)).fetchone()[0]
            if in_flight>=profile.max_concurrency:
                raise PartnerError('RATE_LIMITED',retry=15)
            count_total=db.execute("""SELECT count(*) FROM partner_jobs WHERE workflow_type=?
                                   AND status IN ('queued','running')""",(code,)).fetchone()[0]
            if count_total>=self.settings.queue_limit:
                raise PartnerError('UPSTREAM_UNAVAILABLE',retry=15)
            pricing=db.execute("""SELECT credits FROM partner_prices WHERE workflow_type=? AND duration=? AND resolution=?
                                AND effective_at<=? ORDER BY effective_at DESC LIMIT 1""",
                               (code,request['duration'],request['resolution'],now)).fetchone()
            if not pricing and self.settings.environment=='prod':
                raise PartnerError('UPSTREAM_UNAVAILABLE',retry=60)
            credits=pricing[0] if pricing else 0
            estimate=self.estimates(db,code)
            identifier=token('job')
            execution={'workflow':workflow,'executor':profile.executor,
                       'quality':profile.resolutions[request['resolution']],'timeout':profile.timeout_seconds}
            db.execute("""INSERT INTO partner_jobs
                (id,tenant_id,workflow_type,status,request,plan,credits,quota_period,created_at,due,request_id)
                VALUES(?,?,?,'queued',?,?,?,?,?,?,?)""",
                       (identifier,tenant['id'],code,encoded(request),encoded(execution),credits,period,now,now,request_id))
            db.execute('INSERT OR REPLACE INTO partner_idempotency VALUES(?,?,?,?,?)',
                       (tenant['id'],idem,fingerprint,identifier,now+self.settings.idempotency_seconds))
            event(db,identifier,None,'queued',now)
            ledger(db,{'id':identifier,'credits':credits},'reserve',now)
        LOG.info('partner_submit request_id=%s task_id=%s tenant_id=%s workflow_type=%s prompt_length=%s',
                 request_id,identifier,tenant['id'],code,len(body.prompt))
        return self.accepted({'id':identifier,'workflow_type':code,'created_at':now},estimate),False

    def job_view(self, job):
        body=json.loads(job['request'])
        result=result_from(job,self.settings)
        return dict(object='video_job',task_id=job['id'],status=job['status'],workflow_type=job['workflow_type'],
                    progress=job['progress'],created_at=timestamp(job['created_at']),started_at=timestamp(job['started_at']),
                    finished_at=timestamp(job['finished_at']),
                    request={k:body[k] for k in ('duration','aspect_ratio','resolution','reference_asset_ids','metadata')},
                    result=result,error=json.loads(job['error']) if job['error'] else None,
                    usage={'credits':job['credits'] if job['status']=='succeeded' else 0,
                           'duration_seconds':result['duration'] if result else 0},attempts=job['attempts'])

    def list_jobs(self, tenant, filters, limit):
        status,workflow,after,before,metadata_key,metadata_value,cursor=filters
        conditions,args=['tenant_id=?'],[tenant['id']]
        for clause,value in (('status=?',status),('workflow_type=?',workflow),
                             ('created_at>=?',parse_date(after,'created_after')),
                             ('created_at<=?',parse_date(before,'created_before'))):
            if value is not None:
                conditions.append(clause)
                args.append(value)
        if (metadata_key is None)!=(metadata_value is None):
            raise PartnerError('INVALID_ARGUMENT','metadata_key','provide both metadata_key and metadata_value')
        if metadata_key is not None:
            conditions.append('EXISTS(SELECT 1 FROM json_each(partner_jobs.request,\'$.metadata\') WHERE key=? AND CAST(value AS TEXT)=?)')
            args.extend((metadata_key,metadata_value))
        if cursor:
            at,identifier=cursor_decode(cursor,self.settings.secret)
            conditions.append('(created_at,id)<(?,?)')
            args.extend((at,identifier))
        rows=self.accounts.rows('SELECT * FROM partner_jobs WHERE '+' AND '.join(conditions)+
                                ' ORDER BY created_at DESC,id DESC LIMIT ?',(*args,limit+1))
        return dict(object='list',data=[self.job_view(row) for row in rows[:limit]],has_more=len(rows)>limit,
                    next_cursor=cursor_encode(rows[limit-1],self.settings.secret) if len(rows)>limit else None)

    def cancel(self, tenant, task):
        now=time.time()
        with self.accounts.transaction() as db:
            job=db.execute('SELECT * FROM partner_jobs WHERE id=? AND tenant_id=?',(task,tenant['id'])).fetchone()
            if not job:
                raise PartnerError('NOT_FOUND')
            if job['status']=='queued':
                finish(db,job,'cancelled',now)
                return 200,{'task_id':task,'status':'cancelled'}
            if job['status']!='running':
                raise PartnerError('JOB_NOT_CANCELABLE')
            db.execute("UPDATE partner_jobs SET cancel_requested=1,due=? WHERE id=? AND status='running'",(now,task))
            return 202,{'task_id':task,'status':'cancelling'}

    def media(self, task, kind, expires, signature):
        if not re.fullmatch(r'job_[0-9a-f]{32}',task) or expires<=time.time():
            raise PartnerError('NOT_FOUND')
        rows=self.accounts.rows("SELECT * FROM partner_jobs WHERE id=? AND status='succeeded'",(task,))
        if not rows:
            raise PartnerError('NOT_FOUND')
        job=rows[0]
        path=f'/v1/media/{task}/{kind}'
        expected=mac(self.settings.secret,f"media:{job['tenant_id']}:{path}:{expires}")
        if expires>job['finished_at']+self.settings.retention_days*86400 or not secrets_equal(signature,expected):
            raise PartnerError('NOT_FOUND')
        file=self.folder/(task+('.mp4' if kind=='video' else '.jpg'))
        if not file.is_file():
            raise PartnerError('NOT_FOUND')
        return FileResponse(file,media_type='video/mp4' if kind=='video' else 'image/jpeg')


def secrets_equal(left,right):
    import hmac
    return left.isascii() and hmac.compare_digest(left,right)


class UploadBodyLimit:
    def __init__(self,app):
        self.app=app

    async def __call__(self,scope,receive,send):
        path=scope.get('path','').removeprefix(scope.get('root_path',''))
        if scope['type']!='http' or scope['method']!='POST' or path!='/assets':
            await self.app(scope,receive,send)
            return
        size=0

        async def limited_receive():
            nonlocal size
            message=await receive()
            size+=len(message.get('body',b''))
            if size>MAX_UPLOAD_BODY:
                raise StarletteHTTPException(413)
            return message

        await self.app(scope,limited_receive,send)


def create_app(service):
    api=FastAPI(title='LichTV Video API',version='1.0.0',docs_url=None,redoc_url=None,openapi_url=None)
    settings=service.settings
    api.add_middleware(UploadBodyLimit)
    router=APIRouter(responses={status:{'model':ErrorEnvelope} for status in (401,403,404,409,410,413,422,429,503)})

    def error_response(request,error):
        if error.retry:
            request.state.headers['Retry-After']=str(error.retry)
        return JSONResponse(status_code=error.status,content={'error':{
            'code':error.code,'message':error.message,'request_id':request.state.request_id,'details':error.details}})

    @api.middleware('http')
    async def authorize(request: Request, call_next):
        request.state.request_id=token('req')
        request.state.headers={'X-Request-Id':request.state.request_id,'Cache-Control':'no-store',
                               'X-Content-Type-Options':'nosniff'}
        started=time.monotonic()
        from starlette.concurrency import run_in_threadpool
        try:
            path=request.scope['path'].removeprefix(request.scope.get('root_path',''))
            if not path.startswith('/media/'):
                tenant=await run_in_threadpool(authenticate,service.accounts,request.headers.get('authorization'),settings.environment)
                request.state.tenant=tenant
                write=request.method not in ('GET','HEAD')
                await run_in_threadpool(rate_limit,service.accounts,tenant,'write' if write else 'read',
                                        settings.write_qps if write else settings.read_qps,request.state.headers)
                limit=MAX_UPLOAD_BODY if path=='/assets' else MAX_JSON
                try:
                    length=int(request.headers.get('content-length','0'))
                except ValueError:
                    raise PartnerError('INVALID_ARGUMENT','Content-Length','invalid') from None
                if length<0 or length>limit:
                    raise PartnerError('PAYLOAD_TOO_LARGE')
            response=await call_next(request)
        except PartnerError as error:
            response=error_response(request,error)
        except Exception:
            LOG.error('partner_http_error request_id=%s',request.state.request_id)
            response=error_response(request,PartnerError('UPSTREAM_UNAVAILABLE',retry=15))
        for key,value in request.state.headers.items():
            response.headers[key]=value
        LOG.info('partner_http request_id=%s method=%s route=%s status=%s latency_ms=%.1f',
                 request.state.request_id,request.method,getattr(request.scope.get('route'),'path','unmatched'),
                 response.status_code,1000*(time.monotonic()-started))
        return response

    @api.exception_handler(PartnerError)
    async def business_error(request,error):
        return error_response(request,error)

    @api.exception_handler(RequestValidationError)
    async def validation_error(request,error):
        return error_response(request,first_error(error))

    @api.exception_handler(StarletteHTTPException)
    async def http_error(request,error):
        code={400:'INVALID_ARGUMENT',404:'NOT_FOUND',405:'INVALID_ARGUMENT',413:'PAYLOAD_TOO_LARGE'}.get(
            error.status_code,'UPSTREAM_UNAVAILABLE')
        return error_response(request,PartnerError(code))

    @router.get('/workflows', response_model=WorkflowList)
    def workflows(request: Request):
        allowed=json.loads(request.state.tenant['workflows'])
        items=[]
        with closing(service.accounts.connect()) as db:
            for code,profile in settings.workflows.items():
                if not profile.enabled or allowed and code not in allowed:
                    continue
                items.append(dict(code=code,name=profile.name,enabled=service.profile_ready(profile),
                                  reference=profile.reference.model_dump()|{'required':profile.reference.min>0},
                                  durations=profile.durations,aspect_ratios=profile.aspect_ratios,
                                  resolutions=list(profile.resolutions),workflow_params_schema=profile.workflow_params_schema,
                                  estimated_queue_seconds=service.estimates(db,code)))
        return {'object':'list','data':items}

    @router.post('/assets',status_code=201,response_model=AssetView)
    def upload(request:Request,file:Annotated[UploadFile,File()],purpose:Annotated[str,Form()]='other',
               workflow_type:Annotated[str|None,Form()]=None):
        return service.upload(request.state.tenant,file,purpose,workflow_type)

    @router.get('/assets/{asset_id}',response_model=AssetView)
    def asset(asset_id:str,request:Request):
        with closing(service.accounts.connect()) as db:
            return asset_view(owned_asset(db,request.state.tenant['id'],asset_id,time.time()))

    @router.post('/video-jobs',status_code=202,response_model=Accepted,
                 openapi_extra={'requestBody':{'required':True,'content':{'application/json':{
                     'schema':{'$ref':'#/components/schemas/JobInput'}}}}})
    async def submit(request:Request,response:Response,idem:Annotated[str|None,Header(alias='Idempotency-Key')]=None):
        from starlette.concurrency import run_in_threadpool
        payload=bytearray()
        async for chunk in request.stream():
            if len(payload)+len(chunk)>MAX_JSON:
                raise PartnerError('PAYLOAD_TOO_LARGE')
            payload.extend(chunk)
        try:
            raw=json.loads(payload)
        except (ValueError,UnicodeError,RecursionError):
            raise PartnerError('INVALID_ARGUMENT','body','expected JSON') from None
        tenant=request.state.tenant
        try:
            result,replay=await run_in_threadpool(service.submit,tenant,raw,idem,request.state.request_id)
        except PartnerError as error:
            if error.code=='CONTENT_REJECTED':
                def record():
                    with service.accounts.transaction() as db:
                        audit(db,tenant['id'],'content_rejected',request.state.request_id)
                await run_in_threadpool(record)
            raise
        response.headers['Location']='/v1/video-jobs/'+result['task_id']
        if replay:
            response.headers['Idempotent-Replay']='true'
        def remaining_quota():
            with closing(service.accounts.connect()) as db:
                return quota(db,tenant,time.time())[1]
        remaining=await run_in_threadpool(remaining_quota)
        request.state.headers['X-Quota-Remaining']=str(remaining) if remaining is not None else 'unlimited'
        return result

    @router.get('/video-jobs',response_model=JobList)
    def jobs(request:Request,status:Status|None=None,workflow_type:str|None=None,created_after:str|None=None,
             created_before:str|None=None,metadata_key:str|None=None,metadata_value:str|None=None,
             cursor:Annotated[str|None,Query(max_length=300)]=None,limit:Annotated[int,Query(ge=1,le=100)]=20):
        return service.list_jobs(request.state.tenant,(status,workflow_type,created_after,created_before,
                                                       metadata_key,metadata_value,cursor),limit)

    @router.get('/video-jobs/{task_id}',response_model=JobView)
    def job(task_id:str,request:Request):
        return service.job_view(service.owned_job(request.state.tenant['id'],task_id))

    @router.post('/video-jobs/{task_id}/cancel',response_model=CancelView,responses={202:{'model':CancelView}})
    def cancel(task_id:str,request:Request,response:Response):
        status,value=service.cancel(request.state.tenant,task_id)
        response.status_code=status
        with closing(service.accounts.connect()) as db:
            remaining=quota(db,request.state.tenant,time.time())[1]
        request.state.headers['X-Quota-Remaining']=str(remaining) if remaining is not None else 'unlimited'
        return value

    @router.get('/media/{task_id}/{kind}',include_in_schema=False)
    def media(task_id:str,kind:Literal['video','cover'],expires:int,signature:Annotated[str,Query(max_length=64)]):
        return service.media(task_id,kind,expires,signature)

    api.include_router(router)
    default_openapi=api.openapi

    def openapi():
        schema=default_openapi()
        schema['servers']=[{'url':settings.public_base_url+'/v1'}]
        components=schema.setdefault('components',{})
        components.setdefault('schemas',{})['JobInput']=JobInput.model_json_schema()
        components['securitySchemes']={'PartnerKey':{'type':'http','scheme':'bearer'}}
        schema['security']=[{'PartnerKey':[]}]
        for header in schema['paths']['/video-jobs']['post']['parameters']:
            if header['name']=='Idempotency-Key':
                header.update(required=True,schema={'type':'string','minLength':16,'maxLength':128})
        return schema
    api.openapi=openapi
    api.add_api_route('/openapi.json',openapi,include_in_schema=False)
    return api


def install(app,accounts,runtime,start_worker):
    settings=load_settings(accounts.root)
    if settings is None:
        return
    service=PartnerVideo(accounts,runtime,settings)
    app.state.partner_video=service
    app.mount('/v1',create_app(service), name='partner-video')
    if start_worker:
        from studio_partner_runner import start

        @app.on_event('startup')
        def start_partner_worker():
            start(service)
