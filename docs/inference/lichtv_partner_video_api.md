# LichTV 视频生成 API v1 联调手册

甲方服务端使用同一套 HTTPS 接口完成参考图上传、任务提交、查询、取消和下载。通过 `workflow_type` 选择生成档位。测试和生产各自使用网关地址和 Bearer 密钥，由 LichTV 运营方发放。

可将 [OpenAPI 定义](lichtv_partner_video_openapi.json) 和 [Postman 集合](lichtv_partner_video_postman.json) 导入 Postman。将集合的 `base_url` 改成实际 HTTPS 地址，末尾不带 `/v1`。把 `api_key` 存入 Postman Vault、受保护的本地环境变量或服务端密钥管理服务。集合中的 `api_key` 变量默认留空。

当前甲方测试基础地址为 `https://drama.lianchengtech.cn`。联调请使用单独发放的测试 Key（`lct_test_` 前缀）。测试租户使用独立额度，视频任务与网站业务共享单卡 GPU 队列。

## 1. 选择档位

| 编码 | 用途 | 参考图 | 时长 | 分辨率 | 部署配置中的 H3 模板 |
| --- | --- | --- | --- | --- | --- |
| `00` | 分镜预览 | 0–1 张 | 4、5、6 秒 | 720p 级 | 纯文本 U03，带图 U00 |
| `22` | 多角色短剧对白 | 1–4 张 | 5、10 秒 | 720p、1080p 级 | U22 9 图 3 音模板，首期 API 开放参考图 |
| `24` | 综合成片与运镜 | 1–2 张 | 5、10 秒 | 720p、1080p 级 | U24 文武双修 |

客户端启动或切换环境时请求 `GET /v1/workflows`，用返回值渲染参考图数量、画幅、时长、分辨率及特有参数。列表中的 `enabled` 会反映配置的模板是否已经注册且可匹配能力。它是准入信息。实时 GPU 排队和生成结果通过任务接口查看。

传图顺序对应提示词中的图 1、图 2 等。使用 22 档时，可以用 `workflow_params.dialogue` 指定说话人和台词。用 24 档时，可以用 `camera_motion`、`action_intensity` 引导模型。第二张图以参考图槽传给 U24，并在提示词中用于首帧构图引导。对白、运镜和首帧内容由模型生成。00 档带图使用的 U00 模板目前没有开放随机种子，使用该模式时请省略 `seed`。成片的实际像素、时长、帧率和声轨以 `result` 为准。

本次测试中 24 档选择 `720p` 时，U24 保留了工作流自带的放大后处理，返回 1088 × 1920。下游需要固定像素时，请以 `result.width` 和 `result.height` 核对输出。

## 2. 最小调用流程

以下示例假定已在本地环境中设置 `LICHTV_BASE_URL` 和 `LICHTV_API_KEY`，并且安装了 `curl` 与 `jq`。所有请求和响应中的日期采用 UTC。

### 第一步　检查档位

```bash
curl -fsS -H "Authorization: Bearer $LICHTV_API_KEY" "$LICHTV_BASE_URL/v1/workflows" | jq .
```

### 第二步　上传参考图

每次上传一张 JPG、PNG 或 WebP，单张上限 20 MiB，建议短边至少 720px。`purpose` 可选 `character`、`scene`、`first_frame`、`last_frame`、`other`。上传成功返回 201 和 `asset_id`。同租户内可重复引用。

```bash
ASSET_ID=$(curl -fsS -H "Authorization: Bearer $LICHTV_API_KEY" \
  -F "file=@./character.png" -F "purpose=character" -F "workflow_type=24" \
  "$LICHTV_BASE_URL/v1/assets" | jq -er '.asset_id')
```

用 `GET /v1/assets/{asset_id}` 查图片尺寸、摘要和到期时间。素材默认保留 30 天。资产响应提供元数据，下载成片使用任务响应中的签名链接。

### 第三步　提交异步任务

每个逻辑镜头生成请求使用一个长度 16–128 的 `Idempotency-Key`。网络超时或收到 429／503 时，保留原键和请求体重试。同键同体在 24 小时内返回相同的 `task_id`，响应头包含 `Idempotent-Replay: true`。修改时长、参数、素材或提示词后，应使用新键。

```bash
PAYLOAD=$(jq -nc --arg asset "$ASSET_ID" '{
  workflow_type: "24",
  prompt: "参考图1中的角色推开书房门，停顿后侧身回望。",
  reference_asset_ids: [$asset],
  duration: 5, aspect_ratio: "9:16", resolution: "720p",
  workflow_params: {camera_motion: "push_in", action_intensity: "medium"},
  metadata: {episode: "01", shot: "03"}
}')
TASK_ID=$(curl -fsS -H "Authorization: Bearer $LICHTV_API_KEY" \
  -H 'Content-Type: application/json' -H 'Idempotency-Key: episode-01-shot-03-v1' \
  -d "$PAYLOAD" "$LICHTV_BASE_URL/v1/video-jobs" | jq -er '.task_id')
```

纯文本预览请求体：

```json
{
  "workflow_type": "00",
  "prompt": "雨夜街头，霓虹倒影，镜头缓慢向左横移。",
  "duration": 5,
  "aspect_ratio": "16:9"
}
```

双角色对白请求体。将示例素材编号替换为上传结果：

```json
{
  "workflow_type": "22",
  "prompt": "两人在诊室低声交谈。先拍图1的犹豫，再切图2的反应。",
  "reference_asset_ids": ["asset_your_character_1", "asset_your_character_2"],
  "duration": 10,
  "aspect_ratio": "9:16",
  "workflow_params": {
    "multi_shot": 2,
    "dialogue": [
      {"speaker": "图1", "line": "你早就知道了，对吗？"},
      {"speaker": "图2", "line": "我只是不想你受伤。"}
    ]
  }
}
```

### 第四步　查询和取片

`202 Accepted` 表示任务已受理。首次按 `poll_after_seconds` 查询，随后可用 5、10、15 秒逐步延长并封顶 30 秒。达到终态即停止轮询。查询返回 200 时仍需读取 `status`。

```bash
RESPONSE=$(curl -fsS -H "Authorization: Bearer $LICHTV_API_KEY" \
  "$LICHTV_BASE_URL/v1/video-jobs/$TASK_ID")
echo "$RESPONSE" | jq '{status, progress, result, error, usage}'
if [ "$(echo "$RESPONSE" | jq -r '.status')" = succeeded ]; then
  VIDEO_URL=$(echo "$RESPONSE" | jq -er '.result.video_url')
  curl -fsS "$VIDEO_URL" -o shot-03.mp4
fi
```

| 状态 | 调用方行为 |
| --- | --- |
| `queued`、`running` | 保留任务编号，等回调或继续轮询 |
| `succeeded` | 下载 `result.video_url`、`result.cover_url`，按 `usage` 对账 |
| `failed` | 查询 `error.code`，修正输入或确认已恢复后，用新幂等键提交新任务 |
| `cancelled` | 停止轮询，生成费用和配额预扣释放 |

成片签名链接默认 24 小时有效，可直接下载并支持 Range 请求。链接到期后，在成片保留的 30 天内重新查询同一任务，获取新链接。将链接当作短时凭证处理，避免写入长期日志。

任务列表支持 `status`、`workflow_type`、`created_after`、`created_before` 和成对的 `metadata_key`／`metadata_value`。使用倒序分页并把返回的 `next_cursor` 原样传给下一页。例如 `GET /v1/video-jobs?workflow_type=24&status=succeeded&metadata_key=episode&metadata_value=01&limit=20`。任务记录默认保留 180 天。

### 取消任务

调用 `POST /v1/video-jobs/{task_id}/cancel`。收到 200 表示排队任务已取消。收到 202 时继续查询，GPU 已开始执行的任务可能继续完成并按结果结算。终态任务返回 409，可查询原任务结果。

## 3. 回调与验签

由 LichTV 运营方预登记甲方 HTTPS 地址，甲方在提交时提供相同的 `callback_url`。服务端发送 `video_job.succeeded`、`video_job.failed` 或 `video_job.cancelled`。同一事件的 `event_id` 和 `X-LichTV-Delivery` 在重试中保持一致。

用运营方发放的回调密钥对 `<秒级时间戳>.<原始 HTTP 正文字节>` 计算 HMAC-SHA256 十六进制摘要，与 `X-LichTV-Signature` 里的 `v1` 做常数时间比较。校验 `t` 在受理时钟窗口内（建议 5 分钟），用 `event_id` 幂等入库后返回 2xx。保留原始字节，避免 JSON 重新序列化改变签名。超时或失败后依次退避 10、60、300、900、3600 秒。回调可达性与任务生成结果独立，使用查询接口兜底。

## 4. 错误码和排查

错误响应包含 `error.code`、`message`、`request_id` 和 `details`。报障时提供 `X-Request-Id`、任务编号和请求时间。默认限流为读 30/秒、写 10/秒，允许两倍突发容量。读取 `X-RateLimit-Limit`、`X-RateLimit-Remaining`、`X-RateLimit-Reset`、`X-Quota-Remaining`，按 `Retry-After` 退避重试。

| HTTP | 错误码 | 处理 |
| --- | --- | --- |
| 401 | `UNAUTHORIZED` | 检查密钥、所属环境和撤销状态 |
| 403 | `FORBIDDEN_WORKFLOW`、`QUOTA_EXCEEDED` | 核对档位授权或月配额 |
| 404 | `NOT_FOUND` | 核对任务、素材编号、租户或签名链接 |
| 409 | `IDEMPOTENCY_CONFLICT`、`JOB_NOT_CANCELABLE` | 核对原幂等请求，或查询终态 |
| 410 | `ASSET_EXPIRED` | 重新上传参考图 |
| 413 | `PAYLOAD_TOO_LARGE` | 文件压缩至 20 MiB 以内 |
| 422 | `INVALID_ARGUMENT`、`REFERENCE_REQUIRED`、`REFERENCE_COUNT_INVALID`、`UNSUPPORTED_ENUM`、`ASSET_TYPE_UNSUPPORTED`、`CONTENT_REJECTED` | 按 `details` 和当前工作流能力修正 |
| 429 | `RATE_LIMITED` | 按 `Retry-After` 退避，降低并发 |
| 503 | `UPSTREAM_UNAVAILABLE` | 用原键重试，持续出现时联系值班人员 |
| 200，任务失败 | `GENERATION_FAILED`、`UPSTREAM_TIMEOUT`、`UPSTREAM_UNAVAILABLE`、`INVALID_ARGUMENT` | 读取 `status` 与 `error`，按终态处理 |

## 5. LichTV 部署和验收

新接口在未配置的环境中默认关闭。新建独立环境时，分别配置数据目录、服务进程、TLS 域名和密钥。以下操作在网关应用目录执行，使用运行服务的用户，并替换示例目录与域名。测试目录需要部署实际工作流目录 `workflow-catalog.json`、GPU 节点配置及其节点目录。测试 GPU 应独立分配，或用同一个 GPU 调度入口协调资源。

```bash
python manage_partner_video.py --data-dir "$PARTNER_DATA" init \
  --environment test --base-url https://api-test.example.com
python manage_partner_video.py --data-dir "$PARTNER_DATA" create-tenant "集成测试" --quota 100
python manage_partner_video.py --data-dir "$PARTNER_DATA" issue-key "$PARTNER_TENANT" 00 22 24
python manage_partner_video.py --data-dir "$PARTNER_DATA" add-callback "$PARTNER_TENANT" \
  https://client.example.com/lichtv/events
python studio_api.py --data-dir "$PARTNER_DATA" --port 16128
```

将 `lichtv-partner-api.conf` 加入该环境的 HTTPS 虚拟主机；同一服务器运行两个网关时，使用不同的环回端口，并修改代理目标。确认 `nginx -t` 成功后重载。用带密钥的 `GET /v1/openapi.json` 获取该环境的接口定义，并核对 `GET /v1/workflows` 的映射和可用状态。

生产启用时用 `init --environment prod`，通过 `--block-term` 录入经审批的基础拦截词，可重复添加。按审批结果逐档、逐时长、逐分辨率执行 `set-price <档位> <秒数> <分辨率> <积分>`。缺少价格的生产组合将返回 503。月配额按 UTC 自然月计算，创建任务预留一条任务额度，失败或取消释放，成功结算，内部 GPU 队列复用现有调度且不写入网站会员积分流水。运营命令 `metrics` 可查看任务、工作流和投递状态的计数。用 `revoke-key` 回收凭证，必要时用 `set-status` 暂停租户。可将 `partner-video.json` 中某档 `enabled` 改为 `false` 后重启阻止新任务，再用 `cancel-queued <租户> <档位>` 取消该租户该档的排队任务。

当前实现沿用 LichTV 的单进程调度、SQLite 持久化和私有本地文件存储。部署应配置数据库在线备份、私有结果目录与 GPU 素材目录备份、磁盘容量监控、成功率和排队告警。任务与回调由库内状态恢复，进程重启后会接管未完成的租约。方案中的实际 GPU 验收仍需执行每档至少 10 次，覆盖 U00 带图、双角色对白、综合运镜、竖屏、720p 和 1080p。随后验证 200 QPS 性能、24 小时稳定性、Worker 强制退出恢复、真实 HTTPS 回调和客户端下载，再开放正式密钥。
