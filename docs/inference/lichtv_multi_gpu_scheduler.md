# LichTV 多GPU调度与扩容

本方案把现有单卡账号队列扩为统一资源池。当前真实节点仍是原AutoDL 5090；第二张5090、Pro 6000或其他服务器在准备好兼容推理服务后，通过私有配置加入。预留节点不代表机器已经租用或模型已部署。

实现位于 `examples/deployment/zealman_gateway/studio_gpu_pool.py`，保留原账号、积分、制作项目和工作流API。网站用户不用选择或知道GPU服务器地址。

## 总体结构

```mermaid
flowchart TD
    U[用户账号 / H3画布 / 一键制作] --> A[网站API：鉴权、积分预扣、幂等提交]
    A --> Q[(SQLite持久化任务队列)]
    Q --> S[调度：工作流兼容、健康、空闲比例、用户公平性]
    S --> N1[primary：现有5090 / 独立API]
    S --> N2[第二张5090 / 独立API]
    S --> N3[Pro 6000等 / 适配并验证后加入]
    N1 --> R[按来源节点查询结果与下载]
    N2 --> R
    N3 --> R
    R --> F[账号素材、镜头接续、剪映草稿]
```

网站服务器运行一个调度主进程，每个GPU节点由独立工作线程提交与查询。一个节点的慢响应不阻塞其他节点。每张5090默认一个执行位；两张可用且兼容的5090可以同时执行两个独立任务。这里不把两张卡的显存合并，也不对一个H3采样任务做跨机张量并行。

一台服务器有多张卡时，应为每张卡启动独立推理进程、指定对应GPU、分配独立API端口，然后分别注册节点。把同一个单卡ComfyUI的并发数改成2，并不等于两卡推理，也可能造成显存不足。

## 调度规则

1. **能力过滤**：任务工作流ID必须出现在节点声明的 `workflows` 中，节点私有预设必须满足网站工作流的API参数合同。默认还检查节点实际工作流列表；GPU型号相同不代表模型、插件和工作流齐全。
2. **健康过滤**：检查ComfyUI运行状态与远端队列。离线、停用、排空维护中的节点不接新任务。健康失败后退避重试，恢复后自动重新参与调度。
3. **容量过滤**：同时计入本站准备/提交/运行/待核对的任务和远端已有队列，按较大值占用执行位；不会因外部已有任务而超额派发。
4. **负载选择**：在满足条件的节点中比较占用位/总位，优先负载更低的节点；相同时优先较久未派发的节点。
5. **用户公平**：优先最近未获得派发机会的用户，同用户内部按创建顺序；批量用户不会一直压住后来用户。当前每账号仍最多30项未结束生成任务。
6. **依赖等待**：接续镜头先等来源片段完成、实际提帧，再加入目标节点的第9图片槽；独立镜头可以分配到不同GPU。

没有可用节点时，任务持久化排队，显示等待容量或兼容节点恢复的原因；用户可以在未开始时取消并退回积分。不会静默切换模型、改变工作流或降低画质。

## 状态与失败边界

```text
queued → preparing → submitting → running → done
   ↑          │            │          ├→ failed（确认失败，退款）
   │          │            └→ review  └→ review（长时间失联/超时）
   └──────────┘
     只在尚未发送推理POST时，允许返回排队
```

- `preparing`：保留一个节点位并准备素材。尚未发送生成POST，准备失败可退回排队，30秒后再试；服务重启后也可安全重新准备。
- `submitting`：即将/已经发送推理POST。网络超时、服务端错误或未取得任务号时，无法证明GPU没有执行，进入 `review`；**不跨节点重试、不自动重复扣费**。
- `running`：持久化节点ID及远端任务号，只向该节点查询。短时断线继续等待；持续失联默认300秒或任务运行默认7200秒后转待核对，不擅自退款后再生成。
- `review`：只占用来源节点的任务位，不冻结整个资源池。原财务/账号管理员核对该节点的队列与历史，填写真实任务号恢复查询，或确认未执行后退款。软件管理员不能通过此流程调整积分。
- **排空维护**：停止新的选择，已选中的准备/提交任务及已运行任务继续处理。确认活跃任务为0、成片已归档后再关闭服务器。

积分规则仍为每视频秒2积分。创建任务只扣一次，退款只退一次。图像任务沿用当前不扣视频积分的规则；租卡费用与网站积分是两套账。

## 独立API与素材来源

本期适配器名称为 `comfy-panel-v1`，对应当前已接入的ComfyUI制作面板API：

| 功能 | 节点接口 |
|---|---|
| ComfyUI状态 | `GET /api/comfy/status`，含 `running: true` |
| 远端占用 | `GET /api/comfy/proxy/queue`，含两个队列数组 |
| 已安装工作流 | `GET /api/workflow/list`，含 `workflows[].id` |
| 上传图片 | `POST /api/comfy/upload/file`，multipart `file` |
| 提交任务 | `POST /api/workflow/generate`，返回 `prompt_id` |
| 查询结果 | `GET /api/workflow/result?prompt_id=...` |
| 读取文件 | `/output/...` 或 `/api/comfy/view?...` |

**原生ComfyUI的 `/prompt` 接口、FastVideo服务和其他商业视频API不能直接当作这个适配器使用**；需新增相应适配器并验证任务、查询、上传、结果合同。只提供SSH地址也不能证明新实例有模型、插件及兼容API；接入时会先检查这些前置条件。

每个节点拥有独立地址、可选Bearer密钥、工作流能力、并发上限和可选私有工作流预设。私有预设可以使用不同内部节点编号、模型和配置，但当前版本要求公开API别名集合及视频计费类型一致；不一致时拒绝接入，不能隐式把5秒任务变成其他时长。

参考图保存在网站账号目录；配置资源池后，提交时先校验所有权，选定节点后才上传该节点，并按“节点ID＋素材ID”缓存。主5090临时离线不会阻止使用本地已保存的参考图向其他健康节点提交任务。跨GPU的生成图与接续帧会从它们的实际来源读取。

成片保存来源节点和真实远端路径，网站媒体ID保持账号隔离。即使两台机器都生成 `result.mp4`，也不会覆盖或误读；播放、提帧和剪映导出都按来源节点访问。历史未迁移媒体仍回到 `primary`。

**当前是来源代理读取，尚未把所有成片自动备份到对象存储。** 来源服务器离线时，其成片暂时不能下载；其他节点的成片仍可用。停租或重建之前必须下载/归档该节点素材。后续可增加对象存储归档，让已完成作品独立于租卡生命周期。

## 配置、管理接口与权限

私有配置位于 `/data/lichtv-studio/data/gpu-nodes.json`，权限0600，不在Web目录中。示例见 `examples/deployment/zealman_gateway/gpu-nodes.example.json`；示例只列少量工作流，不要直接覆盖现有完整能力清单。

| 接口 | 权限与作用 |
|---|---|
| `GET /scheduler/status` | 登录用户，返回排队数、最早等待秒数、健康节点数、空闲位；不返回节点地址和密钥 |
| `GET /software/gpu-nodes` | `software_admin` / `admin`，节点配置与健康、占用、待核对数；密钥仅返回是否已配置 |
| `PUT /software/gpu-nodes` | 同上，校验并原子保存完整节点列表，无需重启服务 |
| `POST /software/gpu-nodes/probe` | 同上，立即检查节点健康与工作流 |

![GPU资源池管理（隔离预览，第二节点未启用）](../../assets/images/lichtv-gpu-pool-preview.png)

网页入口：**软件管理 → GPU资源池**。可添加节点、编辑工作流能力、设置并发位、启用/停用和排空维护。空密钥输入保留已有密钥；API中可用 `clear_api_key: true` 显式清除。配置审计不记录地址或密钥。

节点ID代表一台实例及其存储身份。已登记的节点不能直接删除或改成另一台服务器地址，应停用保留；登记地址有误时也请另建ID，以避免与正在选择节点的调度线程冲突。重新租用、重建镜像且存储不保留时，创建新节点ID。API密钥可以原节点轮换；底层SSH连接地址变化但仍为同一实例时，可更新对应隧道配置。

所有任务记录 `node_id`、派发快照、等待原因、提交时间与失联时间；`gpu_dispatch_events` 记录选中、准备推迟、提交、接收事件。`gpu_uploads` 保存各节点素材缓存，`gpu_artifacts` 保存成片来源。继续用SQLite backup API备份，同时保留私有节点配置、节点预设和用户素材；不覆盖新产生的余额和订单。已有任务分配到其他GPU后，不应回退到旧的单卡调度代码；维护前先排空并确认任务来源。

## 新GPU到位后的接入步骤

推荐保留现有5090为 `primary`，第二张卡使用 `gpu-5090-2`。Pro 6000具体型号、显存和量化兼容需要现场核验，不能只凭“Pro 6000”名称启用H3工作流。

1. 提供新实例SSH连接方式、登录凭据、GPU型号/显存、镜像或推理服务信息。核实SSH指纹，检查GPU、模型、插件、API、工作流及磁盘。
2. 为新实例配置独立SSH密钥和固定主机指纹，建立网站服务器到GPU面板的私有隧道，如 `127.0.0.1:16009 → 新实例127.0.0.1:6008`。只转发所需面板API，不向网站用户公开GPU SSH或裸ComfyUI管理接口。
3. 镜像/预设完全相同时可先复用已验证主节点预设；不同时为新节点建立私有 `node-catalogs/<节点ID>.json`，核对API别名、秒数、参考图和工作流映射。
4. 新增节点，先保持停用。检查API认证、健康与能力；确认后启用，先进行一条短视频验收，核对扣分、成片、参考图与下载，再同时提交两项独立任务测双卡吞吐。
5. 用同一模型、画幅、步数和后处理记录实际耗时与费用，再决定各节点任务位和后续扩容。加入机器无需改前端或重新绑定每个用户账号。

网站服务器命令示例（使用www-data保留数据文件所有权）：

```bash
sudo -u www-data /data/lichtv-studio/venv/bin/python \
  /data/lichtv-studio/app/manage_gpu_nodes.py \
  --data-dir /data/lichtv-studio/data init

sudo -u www-data /data/lichtv-studio/venv/bin/python \
  /data/lichtv-studio/app/manage_gpu_nodes.py \
  --data-dir /data/lichtv-studio/data add \
  --id gpu-5090-2 --name '5090 第二节点' --gpu 'RTX 5090 32GB' \
  --base-url http://127.0.0.1:16009 \
  --workflows API-U00-闹闹版_s API-U03-minimax_h3_light2v-文生视频加速版API-V2

sudo -u www-data /data/lichtv-studio/venv/bin/python \
  /data/lichtv-studio/app/manage_gpu_nodes.py \
  --data-dir /data/lichtv-studio/data enable gpu-5090-2

sudo -u www-data /data/lichtv-studio/venv/bin/python \
  /data/lichtv-studio/app/manage_gpu_nodes.py \
  --data-dir /data/lichtv-studio/data probe gpu-5090-2
```

`init`只执行一次，保留当前完整主节点清单；已有配置时拒绝覆盖。`add`默认停用，可额外传 `--catalog /私有预设路径.json`。`list`、`drain`、`resume`、`disable`同样可用。Bearer密钥可在软件管理中单独填写，命令输出不显示密钥。

隧道模板为 `examples/deployment/zealman_gateway/lichtv-gpu-tunnel@.service`。安装到systemd后，每台实例配置一个0600/0640的私有环境文件 `/data/zealman-gateway/nodes/<节点ID>.env`，由 `zealman-tunnel` 用户读取：

```dotenv
SSH_HOST=新实例SSH主机
SSH_PORT=新实例SSH端口
SSH_USER=root
SSH_KEY=/data/zealman-gateway/ssh/新实例私钥
SSH_KNOWN_HOSTS=/data/zealman-gateway/ssh/新实例known_hosts
LOCAL_PORT=16009
PANEL_PORT=6008
```

已有主节点继续使用原 `zealman-gpu-tunnel.service`。新节点启用 `lichtv-gpu-tunnel@gpu-5090-2.service`，避免端口冲突。私钥和环境文件不提交到仓库；这里不自动更换SSH指纹或购买实例。

## 容量与下一阶段

增加GPU提高的是**独立任务吞吐量**。同一分钟视频的独立分镜可以并行，但“下一段依赖上一段尾帧”的链路必须等待，双卡不会使这条依赖链自动提速一倍。原画布浏览器待派发队列可能串行；需要单项目充分并行时优先使用后台一键制作，关闭镜头依赖并让后台同时入队。多用户任务可共享同一资源池，无需一人固定租一张卡。

本期为单网站主进程、单SQLite控制面，支持最多32个节点；文件锁拒绝同数据目录启动第二个调度进程。它没有控制面高可用、自动租退卡、单卡模型热切换和跨机单任务并行。后续依据排队时长、GPU占用和真实吞吐，再考虑PostgreSQL/任务代理、多调度器租约、对象存储及弹性扩缩容。

## 验证范围

2026-11-18正式站版本 `902af002f811`：已启用真实 `primary` 5090并匹配20个现有工作流；`gpu-5090-2` 与 `gpu-pro6000-1` 仅作停用预留。浏览器验证软件管理员可查看和配置资源池、不能访问财务管理，桌面/手机无脚本错误或横向溢出。后台健康检查持续运行，升级前后8个账号及既有余额、流水、订单、素材和任务记录保持一致。本次未新派发GPU推理，也未声称第二台真实GPU已接通。

![正式资源池：一台在线、两台停用预留](../../assets/images/lichtv-gpu-pool-production.png)

新增17项CPU/本地HTTP协议测试，与原75项回归合计92项：两个独立HTTP后端同时接收任务、容量原子保护、归一化负载、用户公平、能力不符、外部占用、节点掉线恢复、排空、提交响应丢失不重放、重启恢复、跨节点素材与尾帧、同名成片隔离、来源下载/导出、权限与密钥遮蔽、独立预设、隐藏LoadImage参考图、历史数据升级及单调度器锁。

这些模拟后端不进行真实GPU推理，也不证明两张5090的实际速度或模型质量。第二台真实GPU提供后，再做双卡短视频验收和耗时/费用报告。

```bash
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 python -m pytest -c /dev/null \
  --confcutdir=examples/deployment/zealman_gateway \
  examples/deployment/zealman_gateway/test_studio_accounts.py \
  examples/deployment/zealman_gateway/test_studio_payments.py \
  examples/deployment/zealman_gateway/test_studio_api.py \
  examples/deployment/zealman_gateway/test_studio_canvas.py \
  examples/deployment/zealman_gateway/test_studio_story.py \
  examples/deployment/zealman_gateway/test_studio_director.py \
  examples/deployment/zealman_gateway/test_studio_gpu_pool.py -q
```
