"""Bridge durable partner jobs to the existing account scheduler and media worker."""
import http.client
import ipaddress
import json
import logging
import math
import os
import re
import socket
import ssl
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from fastapi import HTTPException

from studio_node_canvas import result_video
from studio_partner_config import callback_origin
from studio_partner_store import ERRORS, encoded, event, finish, mac, token

LOG = logging.getLogger('lichtv.partner.worker')
MAX_VIDEO = 256*1024*1024
SUBMIT_RETRY = (30,120)
PUBLISH_RETRY = (10,30,90)
WEBHOOK_RETRY = (10,60,300,900,3600)


def seed_keys(graph):
    exposed=graph['_api_config'].get('enabledParams',{})
    keys=[]
    for node,value in graph.items():
        if not isinstance(value,dict):
            continue
        for field,parameter in value.get('inputs',{}).items():
            key=node+':'+field
            if field in ('seed','noise_seed') and type(parameter) is int and (
                exposed.get(key) or value.get('class_type') in ('RandomNoise','SelfLiftH3Sampler')
            ):
                keys.append(key)
    return keys


def set_seed(graph, values, seed):
    keys=seed_keys(graph)
    if not keys:
        raise ValueError('engine seed is not controllable')
    config=graph['_api_config']
    for key in keys:
        node,field=key.split(':',1)
        graph[node]['inputs'][field]=seed
        config.setdefault('formValues',{})[key]=seed
        if config['enabledParams'].get(key):
            values[config.get('apiNames',{}).get(key,field)]=seed


def preview_prompt(body):
    return body['prompt']


def dialogue_prompt(body):
    params=body['workflow_params']
    lines=[body['prompt']]
    if 'multi_shot' in params:
        lines.append(f"镜头数：{params['multi_shot']}。")
    if params.get('dialogue'):
        lines.append('按照以下顺序保留说话人与原台词：')
        for line in params['dialogue']:
            lines.append(f"<Picture {int(line['speaker'][1:])}>：[Chinese] {line['line']}")
    return '\n'.join(lines)


def cinematic_prompt(body):
    params=body['workflow_params']
    camera={'push_in':'镜头缓慢向前推进','pull_out':'镜头逐步向后拉远',
            'pan_left':'镜头向左平移','pan_right':'镜头向右平移'}
    intensity={'low':'动作轻微','medium':'动作幅度适中','high':'动作明显且有力度'}
    tips=[camera.get(params.get('camera_motion')),intensity.get(params.get('action_intensity'))]
    if len(body['reference_asset_ids'])>1:
        tips.append('图2用于引导首帧构图')
    return '\n'.join([body['prompt'],*(line for line in tips if line)])


PROMPT_BUILDERS={'preview':preview_prompt,'dialogue':dialogue_prompt,'cinematic':cinematic_prompt}


@dataclass(frozen=True)
class Upstream:
    status: str
    progress: int = 0
    media_id: str | None = None


class StudioExecutor:
    """Use the existing metered site's scheduler without using its consumer ledger."""
    def __init__(self,service):
        self.service=service
        self.accounts,self.runtime=service.accounts,service.runtime

    def existing(self,owner,task):
        rows=self.accounts.rows('SELECT id FROM jobs WHERE user_id=? AND idem=?',(owner,'partner:'+task))
        return rows[0]['id'] if rows else None

    def submit(self, job, owner):
        from studio_accounts import Generation
        existing=self.existing(owner['id'],job['id'])
        if existing:
            return existing
        request,plan=json.loads(job['request']),json.loads(job['plan'])
        refs=[]
        for identifier in request['reference_asset_ids']:
            asset=self.accounts.rows('SELECT canvas_id FROM partner_assets WHERE id=? AND tenant_id=?',
                                     (identifier,job['tenant_id']))
            if not asset:
                raise HTTPException(422,'reference is missing')
            refs.append(asset[0]['canvas_id'])
        builder=PROMPT_BUILDERS[plan['executor']]
        prompt=builder(request)
        if request['negative_prompt']:
            prompt+='\n避免出现：'+request['negative_prompt']
        if not self.runtime.fleet.configured and refs:
            raise HTTPException(503,'registered GPU pool required for reference transfer')
        generation=Generation(workflow_id=plan['workflow'],prompt=prompt,images=refs,seconds=request['duration'],
                              aspect_ratio=request['aspect_ratio'],megapixels=plan['quality'],
                              idempotency_key='partner:'+job['id'])
        payload,seconds=self.runtime.prepare(generation,owner)
        if request['seed'] is not None:
            set_seed(payload['workflow_template'],payload['input_values'],request['seed'])
            payload['_lichtv_partner_seed']=request['seed']
        submitted=self.accounts.create_job(owner,generation.model_dump(),payload,seconds,partner_job=True)
        self.runtime.wake.set()
        return submitted['id']

    def poll(self,owner,identifier):
        rows=self.accounts.rows('SELECT status,progress,result FROM jobs WHERE user_id=? AND id=?',
                                (owner,identifier))
        if not rows:
            return Upstream('failed')
        row=rows[0]
        if row['status']=='done':
            url=result_video(json.loads(row['result'] or '{}'))
            return Upstream('succeeded',100,url.rsplit('/',1)[-1]) if url else Upstream('failed')
        if row['status'] in ('failed','cancelled'):
            return Upstream(row['status'])
        # Uncertain upstream acceptance remains bound to that job until the partner deadline.
        return Upstream('running',min(99,max(0,round(row['progress'] or 0))))

    def cancel(self,owner,identifier):
        with self.accounts.transaction() as db:
            return bool(db.execute("""UPDATE jobs SET status='cancelled',updated_at=?,wait_reason=NULL
                                      WHERE id=? AND user_id=? AND status IN ('queued','preparing')""",
                                   (time.time(),identifier,owner)).rowcount)

    def open_media(self,owner,identifier):
        rows=self.accounts.rows("SELECT * FROM media WHERE user_id=? AND id=? AND kind='output'",(owner,identifier))
        if not rows:
            raise FileNotFoundError('upstream video is absent')
        return self.runtime.open_media(rows[0])


def inspect_video(path):
    import imageio_ffmpeg
    frames=imageio_ffmpeg.read_frames(str(path),output_params=['-threads','1'])
    try:
        info=next(frames)
        next(frames)
    finally:
        frames.close()
    width,height=info['size']
    if not all(math.isfinite(v) and v>0 for v in (info['fps'],info['duration'],width,height)):
        raise ValueError('unreadable video metadata')
    return info


def publish(service,executor,job,owner,media_id):
    import imageio_ffmpeg
    with tempfile.TemporaryDirectory(dir=service.folder,prefix='.stage-') as work:
        source=Path(work)/'source.mp4'
        with executor.open_media(owner,media_id) as remote, source.open('wb') as output:
            size=0
            while block:=remote.read(1024*1024):
                size+=len(block)
                if size>MAX_VIDEO:
                    raise ValueError('video byte limit exceeded')
                output.write(block)
        info=inspect_video(source)
        ffmpeg=imageio_ffmpeg.get_ffmpeg_exe()
        output,cover=Path(work)/'result.mp4',Path(work)/'cover.jpg'
        video='copy' if info.get('codec')=='h264' else 'libx264'
        audio='copy' if info.get('audio_codec')=='aac' else 'aac'
        args=[ffmpeg,'-nostdin','-v','error','-i',str(source),'-map','0:v:0','-map','0:a:0?',
              '-c:v',video,'-c:a',audio,'-movflags','+faststart','-threads','2',str(output)]
        subprocess.run(args,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,
                       check=True,timeout=90)
        subprocess.run([ffmpeg,'-nostdin','-v','error','-i',str(output),'-frames:v','1','-q:v','3',str(cover)],
                       stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,check=True,timeout=30)
        info=inspect_video(output)
        if output.stat().st_size>MAX_VIDEO:
            raise ValueError('output byte limit exceeded')
        info_result={'duration':info['duration'],'width':info['size'][0],'height':info['size'][1],
                     'fps':info['fps'],'has_audio':bool(info.get('audio_codec')),'file_size':output.stat().st_size}
        for source_file,suffix in ((output,'.mp4'),(cover,'.jpg')):
            source_file.chmod(0o600)
            os.replace(source_file,service.folder/(job['id']+suffix))
        return info_result


def error_data(code):
    return {'code':code,'message':ERRORS[code][1],'detail':None}


class Runner:
    def __init__(self, service, executor=None, clock=time.time):
        self.service=service
        self.accounts=service.accounts
        self.executor=executor or StudioExecutor(service)
        self.clock=clock

    def claim(self):
        now=self.clock()
        lease=token('lease')
        with self.accounts.transaction() as db:
            row=db.execute("""SELECT * FROM partner_jobs WHERE status IN ('queued','running')
                             AND due<=? AND (lease_until IS NULL OR lease_until<=?) ORDER BY due,id LIMIT 1""",
                           (now,now)).fetchone()
            if not row:
                return None
            db.execute("""UPDATE partner_jobs SET status='running',started_at=coalesce(started_at,?),lease=?,lease_until=?
                          WHERE id=? AND status=?""",(now,lease,now+360,row['id'],row['status']))
            if row['status']=='queued':
                event(db,row['id'],'queued','running',now)
            return dict(row)|{'status':'running','started_at':row['started_at'] or now,'lease':lease}

    def update(self,job, **values):
        fields=','.join(key+'=?' for key in values)
        with self.accounts.transaction() as db:
            changed=db.execute(f"""UPDATE partner_jobs SET {fields} WHERE id=? AND status='running' AND lease=?""",
                               (*values.values(),job['id'],job['lease'])).rowcount
        if changed:
            job.update(values)
        return changed

    def defer(self,job,delay,**values):
        self.update(job,due=self.clock()+delay,lease_until=None,lease=None,**values)

    def terminal(self,job,status,*,result=None,code=None):
        with self.accounts.transaction() as db:
            complete=finish(db,job,status,self.clock(),result=result,error=error_data(code) if code else None)
        if complete:
            LOG.info('partner_finish task_id=%s request_id=%s tenant_id=%s workflow_type=%s status=%s',
                     job['id'],job['request_id'],job['tenant_id'],job['workflow_type'],status)

    def handle(self,job):
        owner=self.accounts.rows('SELECT u.* FROM users u JOIN partner_tenants t ON t.owner_id=u.id WHERE t.id=?',
                                 (job['tenant_id'],))[0]
        plan=json.loads(job['plan'])
        existing=self.executor.existing(owner['id'],job['id'])
        identifier=job['upstream_id'] or existing
        if job['cancel_requested']:
            if not identifier or self.executor.cancel(owner['id'],identifier):
                self.terminal(job,'cancelled')
                return
            self.update(job,cancel_requested=0)
        if self.clock()-job['started_at']>=plan['timeout']:
            if identifier:
                self.executor.cancel(owner['id'],identifier)
            self.terminal(job,'failed',code='UPSTREAM_TIMEOUT')
            return
        if not identifier:
            attempts=job['attempts']+1
            self.update(job,attempts=attempts)
            try:
                identifier=self.executor.submit(job,owner)
            except (HTTPException,OSError,RuntimeError,ValueError) as error:
                if isinstance(error,HTTPException) and error.status_code in (400,404,422) or isinstance(error,ValueError):
                    self.terminal(job,'failed',code='INVALID_ARGUMENT')
                elif attempts<=len(SUBMIT_RETRY):
                    self.defer(job,SUBMIT_RETRY[attempts-1])
                else:
                    self.terminal(job,'failed',code='UPSTREAM_UNAVAILABLE')
                return
        if not job['upstream_id']:
            self.update(job,upstream_id=identifier)
        result=self.executor.poll(owner['id'],identifier)
        if result.status=='cancelled':
            self.terminal(job,'cancelled')
        elif result.status=='failed':
            self.terminal(job,'failed',code='GENERATION_FAILED')
        elif result.status=='succeeded':
            try:
                details=publish(self.service,self.executor,job,owner['id'],result.media_id)
            except (OSError,RuntimeError,ValueError,StopIteration,subprocess.SubprocessError):
                attempts=job['publish_attempts']+1
                if attempts<=len(PUBLISH_RETRY):
                    self.defer(job,PUBLISH_RETRY[attempts-1],publish_attempts=attempts)
                else:
                    self.terminal(job,'failed',code='GENERATION_FAILED')
            else:
                self.terminal(job,'succeeded',result=details)
        else:
            elapsed=self.clock()-job['started_at']
            delay=min(30,5*2**min(3,int(elapsed//60)))
            self.defer(job,delay,progress=result.progress)

    def step(self):
        if job:=self.claim():
            try:
                self.handle(job)
            except Exception as error:
                LOG.error('partner_job_retry task_id=%s type=%s',job['id'],type(error).__name__)
                self.defer(job,15)
            return True
        return False


def signing_key(settings, tenant):
    return mac(settings.secret,'webhook:'+tenant)


def webhook_signature(secret, stamp, raw):
    import hashlib
    import hmac
    return hmac.new(secret.encode(),str(stamp).encode()+b'.'+raw,hashlib.sha256).hexdigest()


def send_webhook(url, raw, headers):
    parsed=callback_origin(url)
    hostname=parsed.hostname.encode('idna').decode('ascii')
    addresses=socket.getaddrinfo(hostname,443,type=socket.SOCK_STREAM)
    if not addresses or any(not ipaddress.ip_address(item[4][0]).is_global for item in addresses):
        raise ValueError('destination is not public')
    address=addresses[0][4][0]
    tls=ssl.create_default_context()

    class PinnedHTTPS(http.client.HTTPSConnection):
        def connect(self):
            sock=socket.create_connection((address,443),timeout=5)
            try:
                self.sock=tls.wrap_socket(sock,server_hostname=hostname)
            except BaseException:
                sock.close()
                raise

    connection=PinnedHTTPS(hostname,443,timeout=5,context=tls)
    try:
        path=parsed.path or '/'
        connection.request('POST',path+('?' + parsed.query if parsed.query else ''),body=raw,headers=headers)
        return 200<=connection.getresponse().status<300
    finally:
        connection.close()


def callback_step(service, transport=send_webhook, clock=time.time):
    now=clock()
    claim=token('claim')
    with service.accounts.transaction() as db:
        delivery=db.execute("""SELECT * FROM partner_deliveries WHERE status='pending' AND due<=?
                             AND (lease_until IS NULL OR lease_until<=?) ORDER BY due LIMIT 1""",(now,now)).fetchone()
        if not delivery:
            return False
        db.execute('UPDATE partner_deliveries SET claim=?,lease_until=? WHERE id=? AND status=?',
                   (claim,now+90,delivery['id'],'pending'))
    rows=service.accounts.rows('SELECT * FROM partner_jobs WHERE id=?',(delivery['task_id'],))
    if not rows:
        return False
    job=rows[0]
    request=json.loads(job['request'])
    callback=request['callback_url']
    view=service.job_view(job)
    event_type='video_job.'+job['status']
    stamp=int(now)
    body=encoded({'event_id':delivery['event_id'],'event_type':event_type,'created_at':view['finished_at'],
                 'data':{key:view[key] for key in ('task_id','status','workflow_type','result','error','usage')}
                        |{'metadata':request['metadata']}}).encode()
    secret=signing_key(service.settings,job['tenant_id'])
    headers={'Content-Type':'application/json','X-LichTV-Event':event_type,
             'X-LichTV-Delivery':delivery['id'],'X-LichTV-Signature':f't={stamp},v1={webhook_signature(secret,stamp,body)}'}
    try:
        allowed=service.accounts.rows('SELECT 1 FROM partner_callbacks WHERE tenant_id=? AND url=?',(job['tenant_id'],callback))
        ok=bool(allowed and transport(callback,body,headers))
    except (OSError,ValueError,http.client.HTTPException):
        ok=False
    attempts=delivery['attempts']+1
    state='delivered' if ok else 'pending' if attempts<=len(WEBHOOK_RETRY) else 'failed'
    due=clock()+WEBHOOK_RETRY[attempts-1] if state=='pending' else clock()
    with service.accounts.transaction() as db:
        db.execute("""UPDATE partner_deliveries SET status=?,attempts=?,due=?,claim=NULL,lease_until=NULL,last_error=?
                      WHERE id=? AND status='pending' AND claim=?""",
                   (state,attempts,due,None if ok else 'delivery_failed',delivery['id'],claim))
    return True


def cleanup(service, now=None):
    now=time.time() if now is None else now
    settings=service.settings
    with service.accounts.transaction() as db:
        db.execute('DELETE FROM partner_idempotency WHERE expires_at<=?',(now,))
        db.execute('DELETE FROM partner_audit WHERE created_at<?',(now-365*86400,))
        # Keep expired asset records long enough to return 410, and retain data
        # needed by jobs already admitted when the upload was still valid.
        expired=db.execute('''SELECT a.id,a.canvas_id,c.local_file FROM partner_assets a
             LEFT JOIN canvas_assets c ON c.id=a.canvas_id
             WHERE a.expires_at<=? AND a.deleted_at IS NULL AND NOT EXISTS(
               SELECT 1 FROM partner_jobs j,json_each(j.request,'$.reference_asset_ids') r
               WHERE j.tenant_id=a.tenant_id AND r.value=a.id AND (
                   j.status IN ('queued','running') OR EXISTS (
                       SELECT 1 FROM jobs i WHERE i.id=j.upstream_id
                       AND i.status IN ('queued','preparing','submitting','running','review')
                   )
               )
             ) LIMIT 100''',(now,)).fetchall()
        for asset in expired:
            if asset['local_file']:
                Path(asset['local_file']).unlink(missing_ok=True)
            db.execute('UPDATE partner_assets SET deleted_at=? WHERE id=? AND deleted_at IS NULL',(now,asset['id']))
        db.execute('DELETE FROM partner_assets WHERE deleted_at<=?',
                   (now-settings.asset_metadata_grace_days*86400,))
        ids=db.execute('SELECT id FROM partner_jobs WHERE finished_at<=? AND result IS NOT NULL',
                       (now-settings.retention_days*86400,)).fetchall()
        for job in ids:
            for suffix in ('.mp4','.jpg'):
                (service.folder/(job['id']+suffix)).unlink(missing_ok=True)
        cutoff=now-settings.job_retention_days*86400
        for table in ('partner_events','partner_idempotency','partner_ledger','partner_deliveries'):
            db.execute(f'DELETE FROM {table} WHERE task_id IN (SELECT id FROM partner_jobs WHERE finished_at<=?)',
                       (cutoff,))
        db.execute('DELETE FROM partner_jobs WHERE finished_at<=?',(cutoff,))


def recover_worker_leases(service, now):
    # The GPU scheduler already holds the data directory's exclusive process lock.
    with service.accounts.transaction() as db:
        db.execute("""UPDATE partner_jobs SET lease=NULL,lease_until=NULL,due=min(due,?)
                      WHERE status='running' AND lease IS NOT NULL""",(now,))
        db.execute("""UPDATE partner_deliveries SET claim=NULL,lease_until=NULL,due=min(due,?)
                      WHERE status='pending' AND claim IS NOT NULL""",(now,))


def start(service):
    recover_worker_leases(service,time.time())
    runner=Runner(service)
    stop=service.runtime.stop
    def run(work, interval):
        while not stop.is_set():
            try:
                if work():
                    continue
            except Exception as error:
                LOG.error('partner_worker_failure operation=%s type=%s',work.__name__,type(error).__name__)
            stop.wait(interval)

    def janitor():
        cleanup(service)
        return False

    for work,interval in ((runner.step,1),(lambda:callback_step(service),1),(janitor,60)):
        threading.Thread(target=run,args=(work,interval),daemon=True,name='partner-'+work.__name__).start()
