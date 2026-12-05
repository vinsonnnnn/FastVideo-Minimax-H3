"""Persistent owner-scoped production runner; GPU work stays in the metered queue."""
import contextlib
import json
import secrets
import threading
import time
from contextvars import ContextVar

from fastapi import HTTPException, Request
from pydantic import BaseModel, Field

CURRENT_RUN=ContextVar('lichtv_production_run',default=None)


class RunInput(BaseModel):
    project_id:str|None=None
    novel_id:str|None=None
    style_id:str='cinematic'
    shot_count:int=Field(default=12,ge=1,le=20)
    seconds:int=Field(default=5,ge=1,le=15)
    max_video_credits:int=Field(default=120,ge=0,le=600)
    continuity:str=Field(default='off',pattern='^(off|last|random)$')
    stop_after:str=Field(default='export',pattern='^(script|assets|storyboard|video|export)$')
    render_asset_images: bool=True
    script_skill: str=Field(default='',max_length=3000)
    asset_skill: str=Field(default='',max_length=3000)
    storyboard_skill: str=Field(default='',max_length=3000)
    draft_root:str=Field(default='C:/Drafts',max_length=400)
    source_start:int=Field(default=0,ge=0)
    source_end:int|None=None
    idempotency_key:str=Field(min_length=8,max_length=100)


class Runs:
    def __init__(self,app,accounts,runtime):
        self.app,self.accounts,self.runtime=app,accounts,runtime
        with accounts.connect() as db:db.executescript('CREATE TABLE IF NOT EXISTS production_runs(id TEXT PRIMARY KEY,user_id TEXT NOT NULL,project_id TEXT,request_json TEXT NOT NULL,state_json TEXT NOT NULL,status TEXT NOT NULL,stage TEXT NOT NULL,idem TEXT NOT NULL,created_at REAL NOT NULL,updated_at REAL NOT NULL,UNIQUE(user_id,idem));')
        self.lock=threading.Lock()

    def public(self,row):
        state=json.loads(row['state_json'])
        return {key:row[key] for key in ('id','project_id','status','stage','created_at','updated_at')}|{'state':state,'stop_after':json.loads(row['request_json']).get('stop_after','export')}

    def create(self,user,body):
        from studio_story import ModelChoice, is_script_draft
        from studio_director import STYLES
        if bool(body.project_id)==bool(body.novel_id):raise HTTPException(422,'请选择现有项目或小说作为制作来源')
        if body.style_id not in {s['id'] for s in self.app.state.creative_library.styles(user['id'])} and body.style_id!='custom':raise HTTPException(422,'请选择有效风格')
        if body.project_id:
            project=self.runtime.canvas.project(user['id'],body.project_id)
            if body.style_id=='custom' and project.get('visual_style',{}).get('id')!='custom':raise HTTPException(422,'请先保存项目自定义风格')
            if not project.get('script_id'):raise HTTPException(422,'项目需先关联剧本')
            if (not project.get('production_assets') or not project.get('storyboard_ready')
                    or any(is_script_draft(node) for node in project['nodes'])):
                self.app.state.story.model(ModelChoice())
        else:
            self.app.state.story.services['get_novel'](body.novel_id);self.app.state.story.model(ModelChoice())
        raw=json.dumps(body.model_dump(),sort_keys=True,ensure_ascii=False)
        with self.accounts.transaction() as db:
            old=db.execute('SELECT * FROM production_runs WHERE user_id=? AND idem=?',(user['id'],body.idempotency_key)).fetchone()
            if old:
                if RunInput.model_validate_json(old['request_json'])!=body:raise HTTPException(409,'同一制作标识内容不同')
                return self.public(dict(old))
            if db.execute("SELECT 1 FROM production_runs WHERE user_id=? AND status IN ('queued','working','waiting')",(user['id'],)).fetchone():raise HTTPException(409,'当前已有一条制作流程在执行，请先暂停')
            identifier=secrets.token_hex(16);stamp=time.time()
            db.execute("INSERT INTO production_runs VALUES(?,?,?,?,?,'queued','script',?,?,?)",(identifier,user['id'],body.project_id,raw,'{}',body.idempotency_key,stamp,stamp))
            return self.public(dict(db.execute('SELECT * FROM production_runs WHERE id=?',(identifier,)).fetchone()))

    def save(self,identifier,state,stage,status='waiting'):
        with self.accounts.transaction() as db:
            current=db.execute('SELECT status FROM production_runs WHERE id=?',(identifier,)).fetchone()
            if current and current['status']=='paused':status='paused'
            db.execute('UPDATE production_runs SET project_id=?,state_json=?,stage=?,status=?,updated_at=? WHERE id=?',
                (state.get('project_id'),json.dumps(state,ensure_ascii=False),stage,status,time.time(),identifier))

    def tick(self,identifier):
        from studio_accounts import CURRENT_USER,Generation
        from studio_story import AssetPlan,AssetImageJobs,StoryboardPlan,ModelChoice,is_script_draft
        from studio_director import STYLES,ContinuityInput
        if not self.lock.acquire(blocking=False):return
        try:
            records=self.accounts.rows('SELECT * FROM production_runs WHERE id=?',(identifier,))
            if not records or records[0]['status'] not in ('queued','waiting'):return
            run=records[0];state=json.loads(run['state_json']);body=RunInput(**json.loads(run['request_json']))
            users=self.accounts.rows("SELECT * FROM users WHERE id=? AND status='active'",(run['user_id'],))
            if not users:self.save(identifier,state|{'error':'账号已停用'},run['stage'],'error');return
            user=users[0];token=CURRENT_USER.set(user);run_token=CURRENT_RUN.set(identifier)
            try:
                self.save(identifier,state,run['stage'],'working')
                stage=run['stage']
                if stage=='script':
                    if not state.get('project_id'):
                        if body.project_id:state['project_id']=body.project_id
                        else:
                            provider,model=self.app.state.story.model(ModelChoice(), stage='script')
                            script=self.app.state.story.services['adapt']({'novel_id':body.novel_id,'provider_id':provider['id'],'model':model,'source_start':body.source_start,'source_end':body.source_end,'style_id':body.style_id,'custom_skill':body.script_skill})
                            state['script_id']=script['id'];state['project_id']=self.runtime.canvas.import_script(user['id'],script['id'])['project']['id']
                            style=self.app.state.creative_library.style(user['id'],body.style_id)
                            self.app.state.story.mutate(user['id'],state['project_id'],lambda p:p.update(visual_style=style))
                    self.save(identifier,state,'style','done' if body.stop_after=='script' else 'waiting');return
                project=self.runtime.canvas.project(user['id'],state['project_id'])
                if stage=='style':
                    style=next((dict(s) for s in self.app.state.creative_library.styles(user['id']) if s['id']==body.style_id),project.get('visual_style'))
                    if not style:raise HTTPException(422,'请先保存有效风格')
                    if project.get('visual_style') and project['visual_style']['id']!=body.style_id and any(a.get('image_ids') for a in project.get('production_assets',[])):
                        raise HTTPException(409,'已有资产图与本次风格不同，请先在风格与资产图模块调整后继续')
                    self.app.state.story.mutate(user['id'],project['id'],lambda p:p.update(visual_style=style))
                    self.save(identifier,state,'assets');return
                if stage=='assets':
                    if not project.get('production_assets'):
                        project=self.app.state.production_actions['assets'](user,AssetPlan(script_id=project['script_id'],project_id=project['id'],custom_skill=body.asset_skill))['project']
                    missing=[a['key'] for a in project['production_assets'] if not a.get('image_ids')]
                    if not missing or not body.render_asset_images:self.save(identifier,state,'storyboard','done' if body.stop_after=='assets' else 'waiting');return
                    if len(missing)>20:raise HTTPException(422,'一键制作最多20项资产，请在资产图模块分批生成')
                    if not state.get('asset_job_ids'):
                        default='' if any(plan['id'].startswith('API-T4') for plan in self.runtime.catalog) else 'API-B18-Qwenimage2.1'
                        jobs=self.app.state.production_actions['asset_jobs'](user,AssetImageJobs(project_id=project['id'],asset_keys=missing,workflow_id=default,idempotency_key='run-assets-'+identifier))['items']
                        state['asset_job_ids']=[j['id'] for j in jobs]
                    rows=[self.accounts.rows('SELECT status,error FROM jobs WHERE id=? AND user_id=?',(job,user['id']))[0] for job in state['asset_job_ids']]
                    if any(r['status'] in ('failed','cancelled','review') for r in rows):raise HTTPException(409,'资产任务失败或需核对，请在资产图/任务模块处理后继续')
                    self.save(identifier,state,'assets');return
                if stage=='storyboard':
                    shots = [node for node in project['nodes'] if node.get('type') == 'api']
                    raw = sum(is_script_draft(node) for node in shots)
                    if 0 < raw < len(shots):
                        raise HTTPException(409,'当前分镜含手工编辑和原文草稿，请先在分镜页处理原文草稿')
                    if not project.get('storyboard_ready') or raw:
                        project=self.app.state.production_actions['storyboard'](user,StoryboardPlan(project_id=project['id'],shot_count=body.shot_count,seconds=body.seconds,skill_id='h3-storyboard-director',custom_skill=body.storyboard_skill))['project']
                    self.save(identifier,state,'video','done' if body.stop_after=='storyboard' else 'waiting');return
                if stage=='video':
                    nodes=[n for n in project['nodes'] if n['type']=='api']
                    if not nodes or len(nodes)>20:raise HTTPException(422,'一键视频最多20个镜头')
                    cost=sum(int(n.get('api',{}).get('duration',5))*2 for n in nodes)
                    if cost>body.max_video_credits:raise HTTPException(402,f'分镜预计{cost}积分，超过本次上限{body.max_video_credits}；请调整分镜或重新设定预算')
                    state['video_credit_estimate']=cost;state.setdefault('video_job_ids',[])
                    done=self.app.state.story.videos(user['id'],project['id'])['items'];completed={v['scene_id'] for v in done}
                    for index,node in enumerate(nodes):
                        if self.accounts.rows('SELECT status FROM production_runs WHERE id=?',(identifier,))[0]['status']=='paused':return
                        if node['id'] in completed:continue
                        idem='run-video-'+identifier+'-'+node['id']
                        existing=self.accounts.rows('SELECT * FROM jobs WHERE user_id=? AND idem=?',(user['id'],idem))
                        if existing:
                            if existing[0]['id'] not in state['video_job_ids']:state['video_job_ids'].append(existing[0]['id'])
                            continue
                        if body.continuity!='off' and index:
                            project=self.app.state.director.save_continuity(user['id'],project['id'],node['id'],ContinuityInput(enabled=True,source_node_id=nodes[index-1]['id'],frame=body.continuity))
                            node=next(n for n in project['nodes'] if n['id']==node['id'])
                        linked=node.get('continuity',{}).get('enabled')
                        workflow=node.get('api',{}).get('workflowId') or 'API-U00-闹闹版_s'
                        if linked and workflow.startswith('API-U03'):workflow='API-U00-闹闹版_s'
                        model=Generation(workflow_id=workflow,prompt=node['prompt'],seconds=int(node['api'].get('duration',5)),
                            images=[i['path'] if i else '' for i in node.get('images',[])],project_id=project['id'],script_id=project.get('script_id'),scene_id=node['id'],idempotency_key=idem)
                        payload,seconds=self.runtime.prepare(model,user)
                        job=self.accounts.create_job(user,model.model_dump(),payload,seconds);state['video_job_ids'].append(job['id'])
                        self.save(identifier,state,'video','working')
                    self.runtime.wake.set()
                    jobs=[self.accounts.rows('SELECT status FROM jobs WHERE id=?',(job,))[0] for job in state['video_job_ids']]
                    if any(j['status'] in ('failed','cancelled','review') for j in jobs):raise HTTPException(409,'视频任务失败或需核对，请先处理；未执行任务可在任务列表取消退款')
                    if all(j['status']=='done' for j in jobs):self.save(identifier,state,'export','done' if body.stop_after=='video' else 'waiting')
                    else:self.save(identifier,state,'video')
                    return
                if stage=='export':
                    videos=self.app.state.story.videos(user['id'],project['id'])['items']
                    if not videos:raise HTTPException(409,'尚无可导出视频')
                    if len(videos)>12:raise HTTPException(422,'超过12镜头，请在导出模块分批导出')
                    state['draft']=self.app.state.story.services['draft']({'title':project['title'][:80],'urls':[v['url'] for v in videos],'draft_root':body.draft_root})
                    self.save(identifier,state,'done','done')
            except Exception as error:
                state['error']=error.detail if isinstance(error,HTTPException) else '制作步骤异常，已保留当前产出，请检查后继续'
                self.save(identifier,state,run['stage'],'error')
            finally:CURRENT_USER.reset(token);CURRENT_RUN.reset(run_token)
        finally:self.lock.release()

    def work(self):
        while not self.runtime.stop.is_set():
            for run in self.accounts.rows("SELECT id FROM production_runs WHERE status IN ('queued','waiting') ORDER BY created_at LIMIT 20"):
                self.tick(run['id'])
            self.runtime.stop.wait(3)


def install(app,accounts,runtime,user,start_worker):
    runner=Runs(app,accounts,runtime);app.state.production_runs=runner
    @app.post('/production/runs')
    def create(body:RunInput,request:Request):return runner.create(user(request),body)
    @app.get('/production/runs')
    def listing(request:Request):return {'items':[runner.public(r) for r in accounts.rows('SELECT * FROM production_runs WHERE user_id=? ORDER BY created_at DESC LIMIT 30',(user(request)['id'],))]}
    @app.post('/production/runs/{run_id}/{action}')
    def action(run_id:str,action:str,request:Request):
        account=user(request);rows=accounts.rows('SELECT * FROM production_runs WHERE id=? AND user_id=?',(run_id,account['id']))
        if not rows:raise HTTPException(404,'制作流程不存在')
        if action not in ('pause','resume'):raise HTTPException(404,'操作不存在')
        if rows[0]['status']=='done':raise HTTPException(409,'流程已完成')
        state=json.loads(rows[0]['state_json']);state.pop('error',None)
        if action=='resume':
            # Failed paid requests are never replayed automatically.
            state.pop('asset_job_ids',None)
            state['video_job_ids']=[j for j in state.get('video_job_ids',[]) if accounts.rows("SELECT 1 FROM jobs WHERE id=? AND status NOT IN ('failed','cancelled')",(j,))]
        with accounts.transaction() as db:
            if action=='resume' and db.execute("SELECT 1 FROM production_runs WHERE user_id=? AND id!=? AND status IN ('queued','working','waiting')",(account['id'],run_id)).fetchone():
                raise HTTPException(409,'当前已有一条制作流程在执行，请先暂停')
            db.execute('UPDATE production_runs SET status=?,state_json=?,updated_at=? WHERE id=?',('paused' if action=='pause' else 'waiting',json.dumps(state),time.time(),run_id))
        return {'success':True}
    if start_worker:
        with accounts.transaction() as db:db.execute("UPDATE production_runs SET status='paused' WHERE status='working'")
        threading.Thread(target=runner.work,daemon=True,name='lichtv-production-runner').start()
    return runner
