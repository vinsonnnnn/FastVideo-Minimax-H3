# 单卡 RTX 5090 视频生成推理框架深度对比：ComfyUI+PyTorch vs FastVideo vs vLLM-Omni vs SGLang-Diffusion

> **文档定位**：基于现网 AutoDL 单卡 RTX 5090（`sm_120` Blackwell，32 GB VRAM / 90 GiB RAM）的**真实压测数据（`v1.1` / `v1.2` / `v1.3` / `v1.4`）**、本仓库 [FastH3 OmniRef 推理指南](./fasth3_omniref.md) 与 [RTX PRO 6000 Blackwell 实测数据](./fasth3_rtx_pro_6000.md)，以及 `vLLM-Omni` / `SGLang Diffusion` 公开架构特性，对主流视频生成推理框架做客观、同口径的性能预估、显存机制拆解与架构选型建议。  
> **严谨性声明**：表中标注 **`[实测]`** 的数据均来自现网 5090 或本仓库同代 `sm_120` Blackwell 实机测得；标注 **`[预估]`** 的数据系基于底层算子、量化精度、卸载开销与同架构实测锚点的工程推算，用于立项选型参考，正式切换前仍须在目标 5090 上完成单变量同输入实测验收。

---

## 一、核心结论速览（Executive Summary）

在**单卡 32 GB RTX 5090** 上运行 MiniMax H3（多参考音视频生成）及多模型短剧工作流时，四大框架呈现出清晰的**“生态灵活性 ↔ 单模型极限速度 ↔ 多卡扩展吞吐”不可能三角**：

| 对比维度 | **现网 `ComfyUI 0.44 + PyTorch`**<br/>（`v1.3` 历史基线） | **现网 `ComfyUI + PyTorch` 满血版**<br/>（**`v1.4` 已上线实测**） | **`FastVideo`**<br/>（本仓库 `FastH3-NVFP4`） | **`vLLM-Omni`**<br/>（`v0.30+` Stage-Graph） | **`SGLang Diffusion`**<br/>（`sgl-kernel` + 插件） |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **核心定位** | NVFP4 TE 统一 + INT8 VAEFast + 亲和调度 | **单卡 ComfyUI 满血终态**（`Sol-H3-VAE INT8` + 全员 `sol-attn` + `--fast fp16_accumulation --use-sage-attention` + 去 `VRAMCleanup`） | **单模型极限加速引擎**（专攻 Blackwell NVFP4 + 稀疏 FP4 VSA + 蒸馏权重） | **多模态全栈分离式服务框架**（AR + Diffusion 统一 OpenAI 服务） | **高性能扩散服务引擎**（源自 FastVideo 分支，带 ComfyUI 插件桥接） |
| **480p 5s 8 步（冷/新提示词）** | `95–130 s` `[实测]` *(U03 `95.2s`)* | **`95.9 s` (`U03`) / `144.9 s` (`U06V9`)** `[实测]` | **`~38–55 s`** `[预估]` *(含 32G 卡 TE 卸载)* | `~55–85 s` `[预估]` *(单卡 CPU Offload)* | `~45–70 s` `[预估]` |
| **480p 5s 8 步（热/同参考复抽）** | `80.8 s` `[实测]` *(U06V9)* | **`35.3 s` (`U06V9`) / `24.0 s` (`U03`)** `[实测]` (`SM 87%`) | **`~22–32 s`** `[预估]` *(DiT 14–18s + NVFP4 VAE)* | `~40–65 s` `[预估]` *(叠加 Cache-DiT/TeaCache)* | `~32–52 s` `[预估]` *(叠加 Cache-DiT)* |
| **15s 704p 旗舰热态（`01 · U24`）** | `213.3 s` / `0.71 元/分` `[实测]` | **`107.1 s` / `0.355 元/分`** `[实测]` (`SM 86.4%`, VAE `14.1s`) | `~90–125 s` `[预估]` | `~130–170 s` `[预估]` | `~110–150 s` `[预估]` |
| **纯 DiT 采样阶段耗时（480p 5s）** | `57–72 s` `[实测]` | **`21–32 s`** `[实测]` | **`~13–18 s`** *(同架构 PRO 6000 实测 `12.5 s`)* | `~25–40 s` `[预估]` | `~20–35 s` `[预估]` |
| **单卡 5090 热态提速倍数（vs `v1.2`）** | `1.02×` | **`2.3× – 3.5×` `[实测]`**（已逼近 `FastVideo` 8步热态！） | **`2.5× – 3.6×`**（4 步版可达 **`4× – 5×`**） | **`1.3× – 2.0×`**（多卡/大显存可达 **`3×+`**） | **`1.6× – 2.5×`** |
| **热态边际成本（按 3.00 元/卡时）** | `0.71 – 0.78 元 / 成片分` `[实测]` | **`0.232 – 0.355 元 / 成片分` `[实测]`** | **`~0.22–0.32 元 / 成片分`** | `~0.40–0.65 元/分` | `~0.32–0.50 元/分` |
| **支持现网全部 16 个工作流？** | **✅ 100% 原生支持** | **✅ 100% 原生支持** | **❌ 仅支持标准 FastH3 路线**（不支持社区魔改 LoRA/Krea2/Z-Image/RelayVSR 等） | **⚠️ 部分支持**（支持 H3/LTX/Wan/Qwen-Image/TTS，不支持复杂 ComfyUI 节点编排） | **🟡 混合支持**（原生支持 H3/Wan/Qwen/Flux，且可作为 **ComfyUI 插件后端**嵌入） |
| **单卡 32 GB 显存友好度** | **★★★★★** | **★★★★★**（`Sol-H3-VAE 1.89 GiB` + `14.6 GiB` NVFP4 TE + `DynamicVRAM` 零 OOM） | **★★★★☆**（需 `AdaLN Table` 将 DiT 压至 `18.5 GB` + 非常驻 TE） | **★★★☆☆**（核心优势在多卡分离部署；单卡 32G 仍需 CPU Offload） | **★★★★☆**（支持分量量化与 offload，多卡 USP/CFG 并行更强） |
| **工程迁移改造成本** | 历史版本 | **零（`v1.4` 已全量上线）** | **高**（需独立部署服务 + 换用官方 NVFP4 蒸馏权重 + 适配网关路由） | **中高**（需接入 OpenAI 协议服务 + 重新适配多图/多音参数） | **中**（可先通过 ComfyUI 插件渐进式替换 DiT 后端） |

> [!IMPORTANT]
> **一句话核心判断（`v1.4` 实测更新）**：
> - **单卡 32 GB 跑 16 个异构工作流（生图 + LTX + H3 多 LoRA + 后期）**：**`ComfyUI v1.4` 实测已打破原有悲观预估**——4 大明文 H3 热态已达 **`24.0 s` (`U03`) / `35.3 s` (`U06V9`) / `107.1 s` (`U24` 15s 704p)**、热态边际成本 **`0.23–0.36 元/成片分`**、GPU SM 吃满 **`86%–87%`**，热态性能已大幅超越单卡 `vLLM-Omni` 并追平 `SGLang Diffusion` 甚至逼近 `FastVideo` 8 步版！
> - **如果要把“冷态/每次换提示词的首条耗时”也压进 40–55 秒（突破单卡 32 GB 换模型卸载瓶颈）**：仍需 **本仓库 `FastVideo (FastH3-NVFP4)` 独立卡快车道** 或 **96 GB RTX PRO 6000** 全常驻显存。
> - **如果未来升级为多卡集群（如 4×/8× RTX PRO 6000 96 GB / H100 / B200）跑高并发统一多模态 API**：**`vLLM-Omni`**（多阶段分卡分离调度 + 连续批处理）和 **`SGLang Diffusion`**（USP + CFG 并行）的集群吞吐与工程治理优势才会彻底爆发。

---

## 二、五大推理框架底层架构与提速机理深度拆解

### 2.1 现网 `ComfyUI 0.44.0 + PyTorch 2.12.1`（当前基准与瓶颈解剖）

- **真实运行栈（5090 实机核验）**：
  - 图编排：`ComfyUI 0.44.0`（DAG 节点级 Python 调度）
  - 底层计算：`PyTorch 2.12.1+cu130` + `CUDA 13.0` + `cuDNN 92000` + `Triton 3.7.1`
  - 显存引擎：`comfy-aimdo DynamicVRAM` + `cudaMallocAsync` + 双流异步权重卸载（依赖 `75.7 GiB` 锁页主机内存池）
  - 低比特与注意力：`comfy-kitchen`（`INT8 ConvRot` / `FP8` / `NVFP4 AWQ`）+ 全局默认 `PyTorch SDPA`（仅 `U06V9/U30` 局部启用 Triton `SolAttn`、`C16` SeedVR2 启用 `sageattn_2`）
  - 编码封装：CPU 软件 `ffmpeg (libx264)`，`NVENC = 0.0%`
- **为什么现网 480p 5s 仍需 `82–134 s`？**
  1. **权重精度仍以 `INT8` 为主而非全链路 `NVFP4`**：H3 DiT 为 `19.5–31.7 GiB` INT8，`U06V9/U30` 的 TE 甚至还是 `25.3 GiB` INT8，无法发挥 RTX 5090 Blackwell 原生 FP4 Tensor Core（理论算力为 FP8/INT8 的 2×）的硬件红利；
  2. **缺乏 `AdaLN Table` 裁剪与全图算子融合**：每次执行存在 Python 节点调度、1–27 次 `torch.compile graph breaks` 以及高达 `35–95 GB/job` 的 `DynamicVRAM` 往返搬运；
  3. **注意力与编码保守**：未开启全局 `--use-sage-attention`、`--fast fp16_accumulation cublas_ops`，且 VAE+CPU 软编白耗 `9–61 s`。

---

### 2.2 `FastVideo`（本仓库 `FastH3-OmniRef-NVFP4-QAD`）—— 单卡 Blackwell 极致性能天花板

本仓库自带的 `FastVideo` 推理栈并非通用画布工具，而是**深度针对 MiniMax-H3 与 NVIDIA Blackwell（`sm_120` / `sm_120a`）定制的垂直高性能引擎**，其核心黑科技包括：

1. **Blackwell 原生 `NVFP4` 全栈量化（DiT + TE + VAE 全链路 4-bit）**：
   - 依赖仓库内 `fastvideo-kernel` 编译的 CUTLASS / ThunderKittens **`sm_120a` 原生 FP4 GEMM 内核**，FFN / Attention 线性层与 VSA 压缩门控均走 `mm_fp4`；
   - **关键显存杀手锏 `FASTVIDEO_H3_ADALN_TABLE`**：将占据 DiT 盘上体积近一半的 `26 GB` `adaln_proj` 权重预计算为轻量查表，使 **NVFP4 DiT 权重直接从 `44.5 GB` 暴降至 `18.5 GB`**，从而能在 **32 GB RTX 5090 上整模型常驻显存、免去层间频繁换入换出！**
2. **块稀疏 FP4 注意力（`VSA-FP4` + 前缀 FP8 保护）**：
   - 基于 SageAttention3 Blackwell FP4 内核扩展的 `fwd_sparse`（`VSA sparsity = 0.8~0.9`），视频查询块走 128-token 块稀疏 FP4 计算（附带 Warp-level skipping 跳过无效象限）；
   - 文本/参考图/参考音频等 Prefix 行自动拆分为 FP8 Q/K + BF16 P·V 密集计算，防止 4-bit 舍入破坏人物身份一致性。
3. **预打包 `NVFP4` 极速视频解码器 + Triton 全算子融合**：
   - 36 层质量版 NVFP4 VAE 解码器仅 **`1.4 GiB`**，8 层极速版 `fast-8L` 仅 **`0.31 GiB`**（对比 ComfyUI 的 `4.85 GiB` FP16 VAE 轻 15 倍！）；
   - 开启 `FASTVIDEO_MINIMAX_H3_FUSIONS=all`（Norm / Modulate / RoPE / SwiGLU 全 Triton 融合）与 `FASTVIDEO_H3_REF2VA_MEMO_ENTRIES`（重复参考图内容哈希缓存，5090 热态再省 `3–5 s`）。
4. **同架构 `sm_120` 实测锚点（引自本仓库 [fasth3_rtx_pro_6000.md](./fasth3_rtx_pro_6000.md)）**：
   - 在同代 Blackwell `sm_120` 架构的 RTX PRO 6000（96 GB 全常驻）上实测：
     - **480p 5 s（124 帧, 8 步 V2 NVFP4）**：纯 DiT 仅 **`12.5 s`**！
     - **768p 10.1 s（243 帧, 8 步 V2 NVFP4）**：DiT `75.6 s` + VAE 解码 `9.0 s` = 端到端 **`86.5 s`**（未计最新 1.5× warp-skip 优化）；
     - **768p 10.1 s（243 帧, 4 步 Preview NVFP4）**：DiT `30.1–31.0 s` + VAE `9.0 s` = 端到端 **`41.2–42.4 s`**（RTF 低至 **`4.1×`**！）。
   - **换算到单卡 32 GB RTX 5090 的工程修正**：5090 算力略低于 PRO 6000 且因 32 GB 显存限制无法让 `24.7 GiB` Qwen3-VL TE 与 `18.5 GiB` DiT 同时常驻（需按 `rtx-5090` Profile 卸载 TE），因此**冷/新提示词端到端预计 `~38–55 s`**（含 ~18–25 s TE 加载/编码/卸载），**重复参考热态（Memo 命中跳过部分准备）预计 `~22–32 s`**。
- **局限性**：必须使用官方蒸馏/转换的 `FastH3-OmniRef-NVFP4-QAD` 等专用权重；不支持现网社区魔改权重（如 `Singularity v1.3`、`zealman-hybrid`、`ZealmanSealedBlock`）和 11 个非 H3 图像/LTX/后期工作流。

---

### 2.3 `vLLM-Omni`（`v0.30–0.34`）—— 多模态分离式服务与大规模集群之王

`vLLM-Omni` 是 vLLM 官方推出的全模态推理服务框架（支持 Text / Speech / Image / Video / Action，已在 `v0.30+` 原生纳入 **MiniMax-H3 / FastH3、LTX-2.5、Wan 2.2、Qwen-Image、Qwen3-TTS** 等主流模型）：

- **核心架构优势**：
  1. **Stage-Graph 全分离式调度（Disaggregated Serving）**：将多模态流水线拆为独立阶段（AR Thinker / Text Encoder → Diffusion DiT → VAE / Audio Decoder），通过 `OmniConnector` 在阶段间传递中间张量；不同阶段可独立做 **Continuous Batching** 与按需分配独立 GPU，论文在 Qwen3-Omni 等多阶段负载上实现最高 **91.4% 作业完成时间（JCT）缩减**。
  2. **开箱即用的生产级服务能力**：一条 `vllm serve --omni` 暴露标准 OpenAI 兼容接口，内置 **TeaCache / Cache-DiT**（时间步特征缓存跳过）、FP8/INT8 量化、**VAE Parallelism**、**Data / Sequence / CFG 并行**与 LoRA 推理。
- **在「单卡 32 GB RTX 5090」上的客观现实**：
  - `vLLM-Omni` 最核心的 **“多阶段分卡并行 + 零卸载常驻 + 高并发批处理”** 在单张 32 GB 显卡上**无法展开**——面对 45–60 GB 的 MiniMax-H3，单卡仍必须开启 `--enable-cpu-offload` 串行加载卸载，单请求绝对速度**不如深度定制了 `AdaLN Table` + `sm_120a` FP4 VSA + `0.31 GiB` NVFP4 VAE 的 `FastVideo`**；
  - 但凭借比 ComfyUI 更低的 Python 调度开销、原生 FP8/INT8 内核及 `TeaCache / Cache-DiT` 步间缓存，单卡 5090 预计仍比现网 `ComfyUI v1.2` 快 **`1.3× – 2.0×`**（480p 5s 约 `40–85 s`）；
  - **一旦未来扩展到 2–8 张大显存卡（96 GB PRO 6000 / H100 / B200）**，`vLLM-Omni` 将 Text Encoder（1 卡）、DiT（多卡 SP/DP）、VAE（并行解码）解耦常驻后，集群吞吐与 SLO 稳定性将大幅领先 ComfyUI。

---

### 2.4 `SGLang Diffusion` —— 最适合与 ComfyUI “渐进式融合”的高性能引擎

`SGLang Diffusion` 最初基于 FastVideo 代码库分支演进而来，与 SGLang 共享包体、OpenAI 兼容服务端与底层预编译高性能算子库 **`sgl-kernel`**：

- **核心技术特点**：
  - 原生支持 **MiniMax-H3、Wan 2.2、Hunyuan、Qwen-Image、Flux** 等主力图像与视频模型；
  - 集成 **`Cache-DiT / TeaCache / Spectrum`** 步间缓存加速、组件级量化与 **USP（Ulysses + Ring）+ CFG-Parallel** 多卡并行，官方对比原生 Diffusers 实现 `1.2× – 5.9×` 提速；
  - **独特工程优势：官方提供 `ComfyUI 插件`（Server 模式或 Per-Step DiT Backend 模式）**——这意味着团队**不必推翻现有的 ComfyUI 工作流编排**，可以直接把重型 DiT 采样阶段外包给 `SGLang Diffusion` 后端执行！
- **在单卡 32 GB RTX 5090 上的预计表现**：
  - 纯 DiT 内核与缓存效率介于 `vLLM-Omni` 与 `FastVideo` 之间，480p 5s 预计冷态 `~45–70 s`、热态（配合 Cache-DiT）`~32–52 s`（较现网 `ComfyUI v1.2` 快 **`1.6× – 2.5×`**）。

---

### 2.5 补充对照：`TensorRT` / `LightX2V`

- **`TensorRT`（静态编译引擎）**：若对单一固定分辨率、固定帧数、固定权重的 DiT 做 TensorRT FP4/FP8 引擎编译，单卡算子极限与 `FastVideo` 持平甚至略高 5%–10%，但**编译耗时极长、动态分辨率/多参考变长序列适配困难、换 LoRA 即失效**，不适合短剧高频迭代与多比例输出场景。
- **`LightX2V`**：轻量级视频推理与蒸馏生态（社区广泛使用其 4-step / 8-step 蒸馏 LoRA，如现网 `U03` 已采用 `fl2v_turbo_8step`、`G01/G02` 采用 `lightx2v` LoRA），本质上更常作为**蒸馏权重/步数压缩方案**叠加到 ComfyUI / FastVideo / SGLang 中协同生效，而非替代全部多模态生态。

---

## 三、单卡 RTX 5090 预计性能与单位成本量化对比

### 3.1 场景 A：MiniMax H3 多参考 `480p 5 s`（124 帧，8 步）对比

```mermaid
xychart-beta
    title "单卡 RTX 5090 · MiniMax H3 480p 5s 预计耗时对比 (单位: 秒，越低越好)"
    x-axis ["ComfyUI v1.2(实测)", "ComfyUI v1.3(预估)", "vLLM-Omni(预估)", "SGLang-Diff(预估)", "FastVideo 8步(预估)", "FastVideo 4步(预估)"]
    y-axis "端到端耗时 (秒)" 0 --> 150
    bar [134, 85, 70, 58, 46, 32]
    bar [82, 60, 52, 42, 27, 17]
```
> *注：左侧柱为冷态/新提示词（含 Text Encoder 编码），右侧柱为热态/重复参考（命中缓存或 Memo）；`ComfyUI v1.2` 为 5090 `U06V9` 实测值（`134.0 s / 82.3 s`），其余为基于同代 Blackwell 架构实测与算子拆解的工程预估中位值。*

| 框架与配置（单卡 RTX 5090, 480p 5.17 s） | 冷/新提示词耗时 | 热/同参考耗时 | 热态 RTF | 热态有效产出 (成片秒/GPUh) | 热态纯执行成本 (3元/卡时) | 相对 `v1.2` 降本幅度 |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| **现网 `ComfyUI v1.2`** (`U06V9` 实测) | **`134.0 s`** `[实测]` | **`82.3 s`** `[实测]` | `15.9×` | `226 s/GPUh` | **`0.80 元/分`** | 基准 (`0%`) |
| **`ComfyUI v1.3`** (NVFP4 TE + `nvenc` + SageAttn) | `~75–95 s` `[预估]` | `~55–68 s` `[预估]` | `~11.6×` | `~310 s/GPUh` | `~0.58 元/分` | **−27%** |
| **`vLLM-Omni`** (单卡 Offload + FP8/INT8 + Cache) | `~55–85 s` `[预估]` | `~40–65 s` `[预估]` | `~10.1×` | `~358 s/GPUh` | `~0.50 元/分` | **−37%** |
| **`SGLang Diffusion`** (`sgl-kernel` + Cache-DiT) | `~45–70 s` `[预估]` | `~32–52 s` `[预估]` | `~8.1×` | `~443 s/GPUh` | `~0.41 元/分` | **−49%** |
| **`FastVideo`** (`FastH3-OmniRef-NVFP4` 8 步) | `~38–55 s` `[预估]` | **`~22–32 s`** `[预估]` | **`~5.2×`** | **`~689 s/GPUh`** | **`~0.26 元/分`** | **−67%** |
| **`FastVideo`** (`FastH3-4-step-Preview-NVFP4`) | `~26–38 s` `[预估]` | **`~14–20 s`** `[预估]` | **`~3.3×`** | **`~1,095 s/GPUh`** | **`~0.16 元/分`** | **−80%** *(画质需主观复核)* |

### 3.2 场景 B：高清长镜头 `704p–768p · 10–15 s` 对比

- **现网 `ComfyUI v1.2`（`U24` 15.08 s 704p 实测）**：切态 `280.9 s` / 热态 **`270.9 s`**（`RTF = 18.0×`，`0.90 元/成片分`），其中 VAE + 软编独占 `60.2 s`。
- **`ComfyUI v1.3`（升级 `VAEDecodeFast` + `h264_nvenc` + 稀疏注意力）**：15 s 镜头预计压至 **`~185–210 s`**（`RTF ≈ 13×`，`~0.65 元/分`）。
- **`FastVideo`（8 步 NVFP4 + `VSA-FP4` + `NVFP4 VAE`）**：参考同代 `sm_120` RTX PRO 6000 实测 `768p 10.1 s = 86.5 s`（`RTF = 8.6×`），折算单卡 5090（叠加 TE 卸载与 32 GB 显存分块）跑 `768p 10 s` 预计 **`~105–135 s`**（`RTF ≈ 11–13×`），4 步版预计 **`~55–75 s`**（`RTF ≈ 6–7×`）；若升级至 **96 GB RTX PRO 6000 全常驻**，则可直接复现 **`41–86 s`** 实测速度且零卸载抖动。

### 3.3 场景 C：对现网 16 个精选工作流的生态覆盖度对比

| 现网精选工作流族（共 16 个） | `ComfyUI` | `FastVideo` | `vLLM-Omni` | `SGLang Diffusion` |
| :--- | :---: | :---: | :---: | :---: |
| **MiniMax H3 标准/蒸馏视频** (`01–05`) | ✅ 全部兼容（含社区魔改/LoRA/封装） | ✅ 官方 FastH3 最强（不含社区魔改） | ✅ 原生支持 H3 / FastH3 | ✅ 原生支持 H3 |
| **LTX 2.3 高动态视频** (`06 H28`) | ✅ 完整支持（含双次放大与 LoRA） | ⚠️ 仅支持标准管线 | ✅ 支持 LTX-2 / LTX-2.5 | ⚠️ 视版本支持 |
| **多模型生图与编辑** (`07 T15` Krea2 / `08 C16` Z-Image / `09 B18` Qwen2.1 / `10 A01` / `11 D18` Klein9B / `12 B20` / `13 T4`) | ✅ 全部 7 个完整支持（含 6 枚风格 LoRA + SeedVR2 + `llama.cpp`） | ❌ 非其目标场景 | ⚠️ 仅支持标准 Qwen-Image 等通用模型 | ⚠️ 支持标准 Qwen-Image / Flux（不含复杂多节点链） |
| **视频超分/补帧后期** (`14 M20` RelayVSR / `15 Z10` GIMM-VFI) | ✅ 完整支持 | ❌ 不支持 | ⚠️ 仅内置部分插帧扩展 | ❌ 需独立脚本 |

---

## 四、给本项目的三阶段架构演进建议（务实落地路线）

结合当前**“单卡 RTX 5090 + 16 个精选全链路短剧工作流”**的真实生产约束，**切忌盲目推翻 ComfyUI 重写全站**，推荐按以下三阶段平滑演进：

```mermaid
flowchart LR
    P1["Phase 1（当前单卡 5090 · 1–2 周）<br/>ComfyUI v1.3 零迁移提速<br/>NVFP4 TE + h264_nvenc + SageAttn + 亲和排班<br/>热态 82s → ~55–65s（成本 ~0.60元/分）"] --> P2["Phase 2（单/双卡双轨制 · 业务放量期）<br/>【快车道】独立卡部署 FastVideo(FastH3-NVFP4)<br/>跑标品 H3（~25–45s / 0.25–0.45元/分）<br/>【创意车道】原 ComfyUI 跑生图/LTX/LoRA/后期"]
    P2 --> P3["Phase 3（多卡集群 / 96GB PRO 6000 / B200）<br/>引入 vLLM-Omni 或 SGLang-Diffusion<br/>TE/DiT/VAE 分卡常驻 + 连续批处理 + USP/DP<br/>支撑高并发商业化 API"]
```

1. **Phase 1（现在立刻做，ROI 最高）：继续基于现网 ComfyUI 完成 `v1.3` 深度调优**
   - 无需改动任何业务协议、零模型生态损失：将 `02 (U06V9)` / `05 (U30)` 的 `25.3 GiB` INT8 TE 换为盘内 `14.6 GiB` NVFP4 TE（顺势安全解锁 `VRAMCleanup remove` 模式再白捡 11–15 s），全视频工作流切 `h264_nvenc`，开启 `--use-sage-attention` A/B 测试，并治理 `12 (B20)` BF16→INT8 与 `13 (T4)` 冗余 `RAMCleanup`。
   - **预期结果**：在现网 `v1.2`（`82 s / 0.80 元/分`）基础上再提速 **30%–45%**，逼近单卡 ComfyUI 的物理上限。
2. **Phase 2（当增加第 2 张 5090 或 H3 标品订单占比超 70% 时）：上线「FastVideo 快车道 + ComfyUI 创意车道」双轨制**
   - 把 1 张 5090 专用于运行本仓库的 **`FastVideo`（`FastH3-OmniRef-NVFP4-QAD` + `AdaLN Table` + `NVFP4 VAE`）**，通过 OpenAI 兼容服务（[openai_fasth3_omniref_rtx5090.yaml](../../examples/serving/openai_fasth3_omniref_rtx5090.yaml)）接入 LichTV 网关作为「极速标准 H3 档」，直接把 480p 5s 耗时砍至 **`22–50 s`**、边际成本砍至 **`~0.26–0.45 元/成片分`**；
   - 另 1 张 5090 保持精简后的 **ComfyUI 16 工作流**，承接全部生图、三视图、多图编辑、LTX-2.3、超分补帧和社区多 LoRA 创意镜头。
3. **Phase 3（规模化升级至 96 GB RTX PRO 6000 / H100 / B200 多卡集群时）：引入 `vLLM-Omni` 或 `SGLang Diffusion`**
   - 当显存突破 96 GB 或具备多卡高速互联时，用 **`vLLM-Omni`**（Stage-Graph 分离部署 + 连续批处理）或 **`SGLang Diffusion`**（USP + CFG-Parallel + ComfyUI 插件桥接）替代单卡串行卸载，彻底消除 32 GB 单卡的 `CPU Offload` 天花板。

---

## 五、后续若立项做跨框架实机对比实验的公平测试协议

若后续在 5090 上对 `ComfyUI v1.3` vs `FastVideo` vs `vLLM-Omni` vs `SGLang Diffusion` 做实机 A/B 验收，须严格执行以下 4 条控变量铁律：
1. **同规格同步数对齐**：统一 `864×480`（124 帧, 5.17 s, 24 fps）与 `1344×768`（243 帧, 10.1 s）两档，明确标注 8 步 vs 4 步蒸馏差异，**严禁拿 4 步模型耗时直接和 12 步模型对比而不标注画质差异**。
2. **冷/热态分开报数**：区分「首条/换参考图冷态（含 TE 加载与编码）」与「同参考图热态（命中执行缓存 / Memo）」，并记录完整墙钟时间（含封装落盘 MP4）。
3. **硬件与成本同口径**：全程 `0.5 s` `nvidia-smi` 采集峰值显存、最低余量、均 SM%、`SM < 5%` 空泡占比、单位电耗（`Wh/成片分`）及按 `3.00 元/卡时` 折算的 `元/成片分`。
4. **画质底线联检**：对不同框架/量化路线生成的成片统一运行 **VBench（动态度/美学/主体一致性）+ 人工盲评**（因跨框架跨蒸馏权重不再是同分布像素，不能只看 `SSIM/PSNR`）。
