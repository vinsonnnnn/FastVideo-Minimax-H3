"""Owner-scoped node graphs and their relationship-driven video submissions."""
import json
import re
import secrets
import time
from typing import Literal

from fastapi import HTTPException, Request
from pydantic import BaseModel, Field


class VideoSettings(BaseModel):
    seconds: int = Field(default=5, ge=1, le=15)
    workflow: str | None = Field(default=None, max_length=200)
    ratio: str | None = Field(default=None, max_length=80)
    quality: float | None = Field(default=None, ge=.15, le=2, allow_inf_nan=False)


class VideoReference(BaseModel):
    id: str = Field(min_length=1, max_length=80)
    job_id: str | None = Field(default=None, max_length=64)
    subject: str = Field(default='', max_length=40)


class Node(VideoSettings):
    id: str = Field(min_length=1, max_length=90)
    kind: Literal['character', 'location', 'prop', 'image', 'style', 'shot', 'video']
    name: str = Field(min_length=1, max_length=120)
    version: str = Field(default='', max_length=40)
    image_id: str | None = Field(default=None, max_length=80)
    style_id: str | None = Field(default=None, max_length=100)
    x: int = Field(default=20, ge=0, le=100000)
    y: int = Field(default=20, ge=0, le=100000)
    prompt: str = Field(default='', max_length=18000)
    independent: bool = True
    references: list[VideoReference | None] = Field(default_factory=list, max_length=9)
    excluded_refs: list[str] = Field(default_factory=list, max_length=350)
    locked_refs: list[VideoReference | None] | None = Field(default=None, max_length=9)
    continuity: Literal['off','last','random','selected'] = 'off'
    frame_id: str | None = Field(default=None, max_length=80)
    prompt_skill_version: Literal['server','1023','1102'] = 'server'
    legacy_output_ids: list[str] = Field(default_factory=list, max_length=350)


class Edge(BaseModel):
    source: str
    target: str


class Graph(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    nodes: list[Node] = Field(default_factory=list, max_length=350)
    edges: list[Edge] = Field(default_factory=list, max_length=1800)
    revision: int = 0
    video_defaults: VideoSettings = Field(default_factory=VideoSettings)


class CreateGraph(BaseModel):
    title: str = Field(default='未命名节点画布', min_length=1, max_length=120)
    source_project_id: str | None = None


class Generate(BaseModel):
    shots: list[str] = Field(min_length=1, max_length=20)
    request_id: str = Field(min_length=8, max_length=50)
    revision: int


MATERIAL_RELATIONS = {
    frozenset(pair) for pair in (('character','location'), ('prop','location'), ('image','character'),
                                 ('image','location'), ('image','prop'), ('style','location'))
}
EDITOR_RELATIONS = MATERIAL_RELATIONS | {
    frozenset((kind,'shot')) for kind in ('location','prop','image','style','video')
}


def valid_edge(source, target):
    return source.id!=target.id and frozenset((source.kind,target.kind)) in EDITOR_RELATIONS


def neighbors(nodes, edges, identifier):
    return list({node.id:node for e in edges if identifier in (e.source,e.target)
                 for node in (nodes[e.target if e.source==identifier else e.source],)}.values())


def shot_materials(nodes, edges, shot):
    direct = [node for node in neighbors(nodes,edges,shot.id) if node.kind!='video']
    materials = {node.id:node for node in direct}
    for scene in direct:
        if scene.kind == 'location':
            for node in neighbors(nodes,edges,scene.id):
                if node.kind in ('character','prop','image','style'):
                    materials.setdefault(node.id,node)
    return list(materials.values())


def unified_graph(graph, job_node_ids=()):
    """Fold legacy output nodes into their shots while keeping job IDs addressable."""
    nodes = {node.id: node for node in graph.nodes}
    edges = [edge for edge in graph.edges if edge.source in nodes and edge.target in nodes]
    updates = {}
    for node in graph.nodes:
        if node.kind != 'video':
            continue
        sources = [source for source in neighbors(nodes,edges,node.id) if source.kind=='shot']
        if len(sources)==1:
            source=updates.get(sources[0].id,sources[0])
            settings={key:getattr(node,key) for key in ('workflow','ratio','quality') if getattr(node,key) is not None and getattr(source,key) is None}
            if (node.id in job_node_ids or node.workflow) and not source.legacy_output_ids and source.seconds==5:
                settings['seconds']=node.seconds
            updates[source.id]=source.model_copy(update={**settings,'legacy_output_ids':list(dict.fromkeys([*source.legacy_output_ids,node.id]))})
        elif node.prompt or node.id in job_node_ids:
            updates[node.id]=node.model_copy(update={'kind':'shot'})
    retained=[updates.get(node.id,node) for node in graph.nodes if node.kind!='video' or node.id in updates]
    valid_ids={node.id for node in retained}
    return graph.model_copy(update={'nodes':retained,'edges':[edge for edge in edges if edge.source in valid_ids and edge.target in valid_ids]})


def references_for(nodes, edges, shot):
    refs = list(shot.references) + [None]*(9-len(shot.references))
    materials=shot_materials(nodes,edges,shot)
    names={}
    if shot.locked_refs is not None:
        refs=list(shot.locked_refs)+[None]*(9-len(shot.locked_refs))
    for material in materials:
        if material.kind=='style':
            continue
        if material.id in shot.excluded_refs:
            continue
        image=material.image_id or next((n.image_id for n in neighbors(nodes,edges,material.id) if n.kind=='image' and n.image_id),None)
        if not image:
            if shot.locked_refs is None:
                raise HTTPException(422,f'{material.name} 缺少参考图')
            continue
        index=next((i for i,ref in enumerate(refs) if ref and ref.id==image),None)
        if index is None and shot.locked_refs is None:
            index=next((i for i,ref in enumerate(refs) if not ref and (i!=8 or shot.continuity=='off')),None)
            if index is None:
                raise HTTPException(422,'可用参考图槽不足，请解除部分参考或关闭接续参考')
            refs[index]=VideoReference(id=image,subject=material.name[:40])
        if index is not None:
            if material.version:
                names[material.name+':'+material.version]=index
            if sum(other.name==material.name for other in materials)==1:
                names[material.name]=index
    for index,reference in enumerate(refs):
        if reference and reference.subject and sum(r and r.subject==reference.subject for r in refs if r)==1:
            names.setdefault(reference.subject,index)
    return refs,names,materials


def result_video(value):
    if isinstance(value,dict):
        if value.get('type')=='video' and str(value.get('url','')).startswith('/studio-api/accounts/media/'):
            return value['url']
        values=value.values()
    elif isinstance(value,list):
        values=value
    else:
        return None
    return next((result for item in values if (result:=result_video(item))),None)


def install(app, accounts, runtime, user):
    canvas = runtime.canvas
    with accounts.connect() as db:
        db.execute('CREATE TABLE IF NOT EXISTS node_graphs (id TEXT PRIMARY KEY, user_id TEXT NOT NULL, title TEXT NOT NULL, payload TEXT NOT NULL, revision INTEGER NOT NULL, updated_at REAL NOT NULL)')

    def row(owner, graph_id):
        result = accounts.rows('SELECT * FROM node_graphs WHERE user_id=? AND id=?', (owner, graph_id))
        if not result:
            raise HTTPException(404, '节点画布不存在')
        return result[0]

    def graph_jobs(owner, graph_id):
        return accounts.rows("""SELECT * FROM jobs WHERE user_id=? AND json_extract(context_json,'$.node_graph_id')=?
                              ORDER BY created_at DESC LIMIT 400""",(owner,graph_id))

    def import_nodes(owner, project):
        nodes, edges, materials = [], [], {}
        project_assets = {a['key']: a for a in project.get('production_assets', [])}
        for index, old in enumerate(n for n in project['nodes'] if n.get('type') == 'api'):
            settings = (project.get('apiGlobal') if project.get('apiMode')=='global' else old.get('api')) or old.get('api') or {}
            shot = Node(id='shot-'+secrets.token_hex(8),kind='shot',name=(old.get('title') or f'镜头 {index+1}')[:120],
                        prompt=old.get('prompt','')[:18000], seconds=max(1,min(15,int(settings.get('duration') or 5))),
                        x=380+(index%3)*550,y=28+(index//3)*580,workflow=settings.get('workflowId'),
                        ratio=settings.get('aspectRatio'),quality=settings.get('megapixels') or None)
            nodes.append(shot)
            auto = {image:project_assets.get(key,{}) for key,image in (old.get('production_refs') or {}).items()}
            refs=[None]*9
            for slot,image in enumerate((old.get('images') or [])[:9]):
                if not image:
                    continue
                asset = None
                for ref in (image.get('id'), image.get('path') or image.get('url')):
                    if ref:
                        try:
                            asset = canvas.reference_asset(owner, ref)
                            if asset:
                                break
                        except HTTPException:
                            continue
                key = asset['id'] if asset else (image.get('path') or image.get('id') or secrets.token_hex(8))
                if asset:
                    refs[slot]=VideoReference(id=asset['id'],subject=(image.get('subject') or '')[:40],job_id=image.get('history_job_id'))
                if key not in materials:
                    details = auto.get(image.get('id'), {})
                    materials[key] = Node(id='asset-'+secrets.token_hex(8),kind='image',
                                          name=(details.get('name') or image.get('name') or '待补参考图')[:120],
                                          image_id=asset['id'] if asset else None,x=24,y=24+155*len(materials))
                material = materials[key]
                if not any(e.source==material.id and e.target==shot.id for e in edges):
                    edges.append(Edge(source=material.id,target=shot.id))
            shot.references=refs
            if old.get('reference_lock') and any(refs):
                shot.locked_refs=refs.copy()
        return Graph(title=project['title'][:115]+' · 节点',nodes=[*materials.values(),*nodes],edges=edges)

    @app.get('/node-canvas')
    def list_graphs(request: Request):
        owner=user(request)['id']
        return {'items':accounts.rows('SELECT id,title,updated_at FROM node_graphs WHERE user_id=? ORDER BY updated_at DESC LIMIT 100',(owner,))}

    @app.post('/node-canvas')
    def create(body: CreateGraph, request: Request):
        owner=user(request)['id']
        try:
            graph=import_nodes(owner,canvas.project(owner,body.source_project_id)) if body.source_project_id else Graph(title=body.title)
        except (ValueError,TypeError) as error:
            raise HTTPException(422,'导入内容超出节点画布范围，请将原项目分批导入') from error
        identifier=secrets.token_hex(16)
        with accounts.transaction() as db:
            if db.execute('SELECT count(*) FROM node_graphs WHERE user_id=?',(owner,)).fetchone()[0] >= 100:
                raise HTTPException(422,'每个账号最多保存 100 个节点画布')
            db.execute('INSERT INTO node_graphs VALUES(?,?,?,?,0,?)',(identifier,owner,graph.title,graph.model_dump_json(),time.time()))
        return graph.model_dump() | {'id':identifier}

    @app.get('/node-canvas/{identifier}')
    def load(identifier: str, request: Request):
        owner=user(request)['id']
        data=row(owner,identifier)
        jobs=[accounts.job_public(j) for j in graph_jobs(owner,identifier)]
        graph=unified_graph(Graph.model_validate_json(data['payload']),{j['context'].get('node_shot_id') for j in jobs})
        aliases={alias:node.id for node in graph.nodes for alias in node.legacy_output_ids}
        for job in jobs:
            if target:=aliases.get(job['context'].get('node_shot_id')):
                job['context']['node_shot_id']=target
        runtime.fleet.queue_details(jobs)
        return graph.model_dump() | {'id':identifier,'revision':data['revision'],'jobs':jobs}

    @app.put('/node-canvas/{identifier}')
    def save(identifier: str, body: Graph, request: Request):
        owner=user(request)['id']
        stored=Graph.model_validate_json(row(owner,identifier)['payload'])
        nodes={n.id:n for n in body.nodes}
        previous={n.id:n.kind for n in stored.nodes}
        legacy={(e.source,e.target) for e in stored.edges
                if previous.get(e.source)=='character' and previous.get(e.target)=='shot'}
        pairs={(e.source,e.target) for e in body.edges}
        def legal(a,b):
            return a in nodes and b in nodes and (valid_edge(nodes[a],nodes[b])
                or (a,b) in legacy and nodes[a].kind=='character' and nodes[b].kind=='shot')
        if len(nodes)!=len(body.nodes) or len(pairs)!=len(body.edges) or any(not legal(a,b) for a,b in pairs):
            raise HTTPException(422,'请连接兼容的素材与视频节点，避免重复或自连。角色可先连场景。')
        image_ids={ref.id for n in body.nodes for ref in [*n.references,*(n.locked_refs or [])] if ref}
        image_ids.update(value for n in body.nodes for value in (n.image_id,n.frame_id) if value)
        aliases=[alias for n in body.nodes for alias in n.legacy_output_ids]
        if len(set(aliases))!=len(aliases) or set(aliases)&nodes.keys():
            raise HTTPException(422,'旧视频节点归属重复，请重新打开画布')
        if any(n.locked_refs is not None and not any(n.locked_refs) for n in body.nodes):
            raise HTTPException(422,'参考图锁定至少需要一张图片')
        for image_id in image_ids:
            canvas.asset(owner,image_id)
        for style_id in {n.style_id for n in body.nodes if n.style_id}:
            app.state.creative_library.style(owner,style_id)
        with accounts.transaction() as db:
            result=db.execute('UPDATE node_graphs SET title=?,payload=?,revision=revision+1,updated_at=? WHERE id=? AND user_id=? AND revision=?',
                              (body.title,body.model_dump_json(),time.time(),identifier,owner,body.revision))
            if not result.rowcount:
                raise HTTPException(409,'画布已在其他窗口更新，请刷新后继续')
        return {'revision':body.revision+1}

    @app.post('/node-canvas/{identifier}/generate')
    def generate(identifier: str, body: Generate, request: Request):
        from studio_accounts import Generation, VIDEO_RATIOS, video_qualities
        from studio_asset_pipeline import image_capacity
        account=user(request)
        owner=account['id']
        data=row(owner,identifier)
        if data['revision']!=body.revision:
            raise HTTPException(409,'画布已有更新，请先同步')
        graph=Graph.model_validate_json(data['payload'])
        nodes={n.id:n for n in graph.nodes}
        unified=unified_graph(graph)
        unified_nodes={node.id:node for node in unified.nodes}
        aliases={node.id:node.legacy_output_ids for node in unified.nodes if node.legacy_output_ids}
        preceding_shots=[n.id for n in unified.nodes if n.kind=='shot']
        completed=None
        plans=[w for w in runtime.catalog if w.get('duration_key')]
        if len(set(body.shots))!=len(body.shots) or any(s not in nodes or nodes[s].kind not in ('shot','video') for s in body.shots):
            raise HTTPException(422,'请勾选当前画布上的镜头或视频')
        prepared,errors=[],[]
        for shot_id in body.shots:
            try:
                output=unified_nodes.get(shot_id,nodes[shot_id])
                if output.kind=='video':
                    sources=[n for n in neighbors(nodes,graph.edges,output.id) if n.kind=='shot']
                    if len(sources)!=1:
                        raise HTTPException(422,'视频节点需要连接一个镜头')
                    shot=sources[0]
                else:
                    shot=output
                settings=output if output.independent else graph.video_defaults
                if output.kind=='video' and not output.workflow:
                    settings=output.model_copy(update={'workflow':shot.workflow,'ratio':output.ratio or shot.ratio})
                prompt=shot.prompt.strip()
                if not prompt:
                    raise HTTPException(422,'请填写镜头提示词')
                scenes=[node.name for node in neighbors(nodes,graph.edges,shot.id) if node.kind=='location']
                if len(scenes)>1:
                    raise HTTPException(422,'镜头连接了多个场景（'+'、'.join(scenes)+'），请保留本镜头所属场景')
                refs,naming,materials=references_for(nodes,graph.edges,shot)
                if not materials and not any(refs) and shot.continuity=='off' and shot.independent and not settings.workflow:
                    raise HTTPException(422,'没有关联场景或素材。请连线，或明确选择一个文生视频工作流')
                if shot.locked_refs is None:
                    for material in (n for n in materials if n.kind=='style' and n.style_id):
                        style=app.state.creative_library.style(owner,material.style_id)
                        prompt+='\nVisual style: '+style['prompt']
                for name in sorted(naming,key=len,reverse=True):
                    label=f'<Picture {naming[name]+1}>'
                    prompt=prompt.replace('@{'+name+'}',label)
                    prompt=re.sub(re.escape('@'+name)+r'(?![a-zA-Z0-9_:])',lambda _:label,prompt)
                remaining = re.search(r'(?<![\w])@(?:\{([^}]+)\}|([^\s。！？，”’、；@]+))', prompt)
                if remaining:
                    name = next((n.name for n in nodes.values() if remaining[0].lstrip('@{').startswith(n.name)), None)
                    raise HTTPException(422,f'素材「{name or remaining[0]}」未连入当前镜头，或有同名节点。请连线或注明版本')
                if shot.continuity!='off' and shot.locked_refs is None:
                    if refs[8]:
                        raise HTTPException(422,'图9已经有参考图，请先移除后再开启接续')
                    frame_id=shot.frame_id
                    if not frame_id and shot.continuity in ('last','random') and shot.id in preceding_shots:
                        index=preceding_shots.index(shot.id)
                        if index:
                            previous_id=preceding_shots[index-1]
                            if completed is None:
                                completed=[accounts.job_public(j) for j in graph_jobs(owner,identifier) if j['status']=='done' and j['seconds']]
                            source_ids={previous_id,*aliases.get(previous_id,[])}
                            previous=next((j for j in completed if j['context'].get('node_shot_id') in source_ids and result_video(j['result'])),None)
                            if previous:
                                seed=int(secrets_key(body.request_id+'-'+shot.id)[-8:],16)&0x7fffffff
                                frame_id=runtime.director.frame(owner,previous['id'],shot.continuity,seed)['id']
                    if not frame_id:
                        raise HTTPException(422,'请先预提上一镜头的参考帧，或上传／选择一张接续图')
                    refs[8]=VideoReference(id=frame_id)
                images=[ref.id if ref else '' for ref in refs]
                while images and not images[-1]:
                    images.pop()
                selected=next((plan for plan in plans if plan['id']==settings.workflow),None)
                if settings.workflow and not selected:
                    raise HTTPException(422,'所选工作流已不可用，请重新选择')
                from studio_director import continuity_prompt,supports_continuity
                linked=shot.continuity!='off'
                if linked and refs[8]:
                    prompt=continuity_prompt(prompt)
                def supports(plan):
                    return (not plan.get('reference_required') or images) and len(images)<=image_capacity(plan) and (
                        not linked or supports_continuity(plan))
                if selected and not supports(selected):
                    raise HTTPException(422,'所选工作流与当前参考图槽位不匹配，请调整参考图或切换工作流')
                options=sorted((p for p in plans if supports(p)),key=lambda p:bool(p.get('reference_required'))!=bool(images))
                plan=selected or next(iter(options),None)
                if not plan:
                    raise HTTPException(422,'当前参考图设置没有可用的工作流')
                idem=body.request_id+'-'+shot_id
                chosen_ratio=settings.ratio
                ratio=chosen_ratio if chosen_ratio in VIDEO_RATIOS else next(iter(VIDEO_RATIOS))
                if settings.quality is not None and settings.quality not in video_qualities(plan):
                    raise HTTPException(422,'当前工作流不支持所选分辨率，请调整分辨率')
                generation=Generation(workflow_id=plan['id'],prompt=prompt,seconds=settings.seconds,images=images,
                                      aspect_ratio=ratio,megapixels=settings.quality,idempotency_key=secrets_key(idem))
                payload,seconds=runtime.prepare(generation,account)
                if shot.locked_refs is not None:
                    payload['_lichtv_reference_lock']=[image for image in images if image]
                prepared.append((generation, shot_id, payload, seconds))
            except HTTPException as error:
                errors.append({'id':shot_id,'name':nodes[shot_id].name,'detail':error.detail})
        if errors:
            return {'jobs':[], 'errors':errors}
        jobs = [accounts.create_job(account, generation.model_dump() | {'node_graph_id':identifier,'node_shot_id':shot_id},
                                    payload, seconds, node_aliases=aliases.get(shot_id,[])) for generation,shot_id,payload,seconds in prepared]
        runtime.wake.set()
        return {'jobs':jobs,'errors':[]}


    @app.post('/node-canvas/{identifier}/video/{node_id}/export')
    def export_video(identifier: str,node_id: str,body: CreateGraph,request: Request):
        owner=user(request)['id']
        stored=Graph.model_validate_json(row(owner,identifier)['payload'])
        graph=unified_graph(stored,{json.loads(job['context_json'] or '{}').get('node_shot_id') for job in graph_jobs(owner,identifier)})
        node=next((n for n in graph.nodes if n.kind=='shot' and (n.id==node_id or node_id in n.legacy_output_ids)),None)
        if not node:
            raise HTTPException(404,'视频节点不存在')
        if not body.source_project_id:
            raise HTTPException(422,'请选择批量生成板项目')
        with accounts.transaction() as db:
            job_ids=[node.id,*node.legacy_output_ids]
            markers=','.join('?' for _ in job_ids)
            rows=db.execute(f"""SELECT id,context_json,result,input_json FROM jobs WHERE user_id=? AND status='done'
                AND json_extract(context_json,'$.node_graph_id')=? AND json_extract(context_json,'$.node_shot_id') IN ({markers})
                ORDER BY created_at DESC""",(owner,identifier,*job_ids))
            match=next(((job,output) for job in rows if (output:=result_video(json.loads(job['result'] or '{}')))),None)
            if not match:
                raise HTTPException(422,'请先完成视频生成')
            job,output=match
            context=json.loads(job['context_json'] or '{}')
            if context.get('project_id') and context['project_id']!=body.source_project_id:
                raise HTTPException(409,'此成片已回填到另一个批量生成板项目')
            state=db.execute("SELECT payload FROM canvas_files WHERE user_id=? AND name='canvas'",(owner,)).fetchone()
            data=json.loads(state['payload']) if state else {'projects':[]}
            project=next((item for item in data['projects'] if item['id']==body.source_project_id),None)
            if not project:
                raise HTTPException(404,'批量生成板项目不存在')
            shot_id='from_node_'+job['id']
            if not any(node['id']==shot_id for node in project['nodes']):
                if len(project['nodes'])>=500:
                    raise HTTPException(422,'批量生成板项目已达镜头数量上限')
                inputs=json.loads(job['input_json'] or '{}')
                refs=[]
                for image_id in inputs.get('images',[]):
                    asset=db.execute('SELECT id,name FROM canvas_assets WHERE user_id=? AND id=?',(owner,image_id)).fetchone()
                    refs.append({'id':asset['id'],'name':asset['name'],
                                 'path':'/studio-api/canvas/assets/'+asset['id']+'/content'} if asset else None)
                index=len(project['nodes'])
                project['nodes'].append({'id':shot_id,'type':'api','folderName':str(index+1),
                    'title':'节点画布成片','prompt':inputs.get('prompt',''),'imported_video_url':output,
                    'status':'idle','x':40+(index%2)*1220,'y':40+(index//2)*800,
                    'images':(refs+[None]*9)[:9],'audios':[None]*3,'videos':[None],
                    'api':{'workflowId':inputs.get('workflow_id'),'duration':inputs.get('seconds',5),
                        'aspectRatio':inputs.get('aspect_ratio'),'megapixels':inputs.get('megapixels') or .4,'hostId':'host-self'}})
                project['updatedAt']=int(time.time()*1000)
                db.execute("UPDATE canvas_files SET payload=?,updated_at=? WHERE user_id=? AND name='canvas'",
                           (json.dumps(data,ensure_ascii=False),time.time(),owner))
            context.update(project_id=project['id'],scene_id=shot_id)
            db.execute("UPDATE jobs SET context_json=? WHERE id=?",(json.dumps(context),job['id']))
        return {'project_id':body.source_project_id,'scene_id':shot_id}


def secrets_key(value):
    import hashlib
    return 'graph-'+hashlib.sha256(value.encode()).hexdigest()
