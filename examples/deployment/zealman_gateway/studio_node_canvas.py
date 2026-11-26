"""Owner-scoped node graphs and their relationship-driven video submissions."""
import json
import re
import secrets
import time
from typing import Literal

from fastapi import HTTPException, Request
from pydantic import BaseModel, Field


class Node(BaseModel):
    id: str = Field(min_length=1, max_length=90)
    kind: Literal['character', 'location', 'prop', 'image', 'style', 'shot']
    name: str = Field(min_length=1, max_length=120)
    version: str = Field(default='', max_length=40)
    image_id: str | None = Field(default=None, max_length=80)
    style_id: str | None = Field(default=None, max_length=100)
    x: int = Field(default=20, ge=0, le=100000)
    y: int = Field(default=20, ge=0, le=100000)
    prompt: str = Field(default='', max_length=18000)
    seconds: int = Field(default=5, ge=1, le=15)
    workflow: str | None = Field(default=None, max_length=200)
    ratio: str | None = Field(default=None, max_length=80)
    quality: float | None = Field(default=None, ge=.15, le=2, allow_inf_nan=False)


class Edge(BaseModel):
    source: str
    target: str


class Graph(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    nodes: list[Node] = Field(default_factory=list, max_length=350)
    edges: list[Edge] = Field(default_factory=list, max_length=1800)
    revision: int = 0


class CreateGraph(BaseModel):
    title: str = Field(default='未命名节点画布', min_length=1, max_length=120)
    source_project_id: str | None = None


class Generate(BaseModel):
    shots: list[str] = Field(min_length=1, max_length=20)
    request_id: str = Field(min_length=8, max_length=50)
    revision: int


def valid_edge(source, target):
    if source.id == target.id:
        return False
    return (source.kind != 'shot' and target.kind == 'shot'
            or source.kind in ('character', 'prop') and target.kind == 'location')


def shot_materials(nodes, edges, shot):
    direct = [nodes[e.source] for e in edges if e.target == shot.id]
    materials = {node.id:node for node in direct}
    for scene in direct:
        if scene.kind == 'location':
            for edge in edges:
                if edge.target == scene.id:
                    materials.setdefault(edge.source, nodes[edge.source])
    return list(materials.values())


def install(app, accounts, runtime, user):
    canvas = runtime.canvas
    with accounts.connect() as db:
        db.execute('CREATE TABLE IF NOT EXISTS node_graphs (id TEXT PRIMARY KEY, user_id TEXT NOT NULL, title TEXT NOT NULL, payload TEXT NOT NULL, revision INTEGER NOT NULL, updated_at REAL NOT NULL)')

    def row(owner, graph_id):
        result = accounts.rows('SELECT * FROM node_graphs WHERE user_id=? AND id=?', (owner, graph_id))
        if not result:
            raise HTTPException(404, '节点画布不存在')
        return result[0]

    def import_nodes(owner, project):
        nodes, edges, materials = [], [], {}
        project_assets = {a['key']: a for a in project.get('production_assets', [])}
        for index, old in enumerate(n for n in project['nodes'] if n.get('type') == 'api'):
            settings = old.get('api') or {}
            shot = Node(id='shot-'+secrets.token_hex(8),kind='shot',name=(old.get('title') or f'镜头 {index+1}')[:120],
                        prompt=old.get('prompt','')[:18000], seconds=max(1,min(15,int(settings.get('duration') or 5))),
                        x=380+(index%3)*350,y=28+(index//3)*290,workflow=settings.get('workflowId'),
                        ratio=settings.get('aspectRatio'),quality=settings.get('megapixels') or None)
            nodes.append(shot)
            auto = {image:project_assets.get(key,{}) for key,image in (old.get('production_refs') or {}).items()}
            for image in (old.get('images') or []):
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
                if key not in materials:
                    details = auto.get(image.get('id'), {})
                    materials[key] = Node(id='asset-'+secrets.token_hex(8),kind=details.get('kind','image'),
                                          name=(details.get('name') or image.get('name') or '待补参考图')[:120],
                                          image_id=asset['id'] if asset else None,x=24,y=24+155*len(materials))
                material = materials[key]
                if not any(e.source==material.id and e.target==shot.id for e in edges):
                    edges.append(Edge(source=material.id,target=shot.id))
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
        jobs=[accounts.job_public(j) for j in accounts.rows(
            "SELECT * FROM jobs WHERE user_id=? AND json_extract(context_json,'$.node_graph_id')=? ORDER BY created_at DESC LIMIT 400",
            (owner,identifier))]
        runtime.fleet.queue_details(jobs)
        return json.loads(data['payload']) | {'id':identifier,'revision':data['revision'],'jobs':jobs}

    @app.put('/node-canvas/{identifier}')
    def save(identifier: str, body: Graph, request: Request):
        owner=user(request)['id']
        row(owner, identifier)
        nodes={n.id:n for n in body.nodes}
        pairs={(e.source,e.target) for e in body.edges}
        if len(nodes)!=len(body.nodes) or len(pairs)!=len(body.edges) or any(
                a not in nodes or b not in nodes or not valid_edge(nodes[a], nodes[b]) for a,b in pairs):
            raise HTTPException(422,'连线须从素材指向镜头，或从角色、道具指向场景。请检查重复连线')
        for image_id in {n.image_id for n in body.nodes if n.image_id}:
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
        account=user(request)
        owner=account['id']
        data=row(owner,identifier)
        if data['revision']!=body.revision:
            raise HTTPException(409,'画布已有更新，请先同步')
        graph=Graph.model_validate_json(data['payload'])
        nodes={n.id:n for n in graph.nodes}
        plans=[w for w in runtime.catalog if w.get('duration_key')]
        if len(set(body.shots))!=len(body.shots) or any(s not in nodes or nodes[s].kind!='shot' for s in body.shots):
            raise HTTPException(422,'请勾选当前画布上的镜头')
        prepared,errors=[],[]
        for shot_id in body.shots:
            try:
                shot=nodes[shot_id]
                prompt=shot.prompt.strip()
                if not prompt:
                    raise HTTPException(422,'请填写镜头提示词')
                scenes=[nodes[edge.source].name for edge in graph.edges if edge.target==shot_id and nodes[edge.source].kind=='location']
                if len(scenes)>1:
                    raise HTTPException(422,'镜头连接了多个场景（'+'、'.join(scenes)+'），请保留本镜头所属场景')
                materials=shot_materials(nodes, graph.edges, shot)
                if not materials and not shot.workflow:
                    raise HTTPException(422,'没有关联场景或素材。请连线，或明确选择一个文生视频工作流')
                # @提及用于把节点名称对齐到已连线图槽，不会绕过显式断线。
                images=[]
                for material in materials:
                    if material.kind=='style':
                        if material.style_id:
                            style=app.state.creative_library.style(owner,material.style_id)
                            prompt+='\nVisual style: '+style['prompt']
                        continue
                    if not material.image_id:
                        raise HTTPException(422,f'{material.name} 缺少参考图')
                    if material.image_id not in images:
                        images.append(material.image_id)
                naming={}
                for material in materials:
                    if not material.image_id or material.image_id not in images:
                        continue
                    value=f'<Picture {images.index(material.image_id)+1}>'
                    if material.version:
                        naming[f'{material.name}:{material.version}']=value
                    if sum(other.name==material.name for other in materials)==1:
                        naming[material.name]=value
                for name in sorted(naming,key=len,reverse=True):
                    prompt=prompt.replace('@{'+name+'}',naming[name])
                    prompt=re.sub(re.escape('@'+name)+r'(?![a-zA-Z0-9_:])',naming[name],prompt)
                remaining = re.search(r'(?<![\w])@(?:\{([^}]+)\}|([^\s。！？，”’、；@]+))', prompt)
                if remaining:
                    name = next((n.name for n in nodes.values() if remaining[0].lstrip('@{').startswith(n.name)), None)
                    raise HTTPException(422,f'素材「{name or remaining[0]}」未连入当前镜头，或有同名节点。请连线或注明版本')
                if len(images)>9:
                    raise HTTPException(422,'每个镜头最多可连 9 张不同参考图')
                selected=next((plan for plan in plans if plan['id']==shot.workflow),None)
                if selected and bool(selected.get('reference_required'))!=bool(images):
                    raise HTTPException(422,'所选工作流与当前参考图不匹配，请调整连线或切换工作流')
                options=[p for p in plans if bool(p.get('reference_required'))==bool(images)]
                plan=selected or next(iter(options),None)
                if not plan:
                    raise HTTPException(422,'当前参考图设置没有可用的工作流')
                idem=body.request_id+'-'+shot_id
                ratio=shot.ratio if shot.ratio in VIDEO_RATIOS else next(iter(VIDEO_RATIOS))
                quality=shot.quality if shot.quality in video_qualities(plan) else None
                generation=Generation(workflow_id=plan['id'],prompt=prompt,seconds=shot.seconds,images=images,
                                      aspect_ratio=ratio,megapixels=quality,idempotency_key=secrets_key(idem))
                payload,seconds=runtime.prepare(generation,account)
                prepared.append((generation, shot_id, payload, seconds))
            except HTTPException as error:
                errors.append({'id':shot_id,'name':nodes[shot_id].name,'detail':error.detail})
        if errors:
            return {'jobs':[], 'errors':errors}
        jobs = [accounts.create_job(account, generation.model_dump() | {'node_graph_id':identifier,'node_shot_id':shot_id},
                                    payload, seconds) for generation,shot_id,payload,seconds in prepared]
        runtime.wake.set()
        return {'jobs':jobs,'errors':[]}


def secrets_key(value):
    import hashlib
    return 'graph-'+hashlib.sha256(value.encode()).hexdigest()
