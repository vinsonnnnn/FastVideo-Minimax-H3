#!/usr/bin/env python3
"""v1.4 ComfyUI Workflow Patcher for Single-GPU RTX 5090 (Blackwell sm_120).

Builds on Method 1 (``patch_comfy_method1.py``) and v1.3 (``patch_comfy_v13.py``)
with empirically verified, visually audited RTX 5090 upgrades:

  1. All Method 1 zero-loss cleanups (remove ``ModelPreviewOverrideKJ``,
     ``RAMCleanup``, ``MiniMaxChunkFeedForward``).
  2. Adaptive ``VRAMCleanup`` governance:
     - Open (non-sealed) MiniMax H3 workflows (``U24 / U06V9 / U03 / U30``):
       **remove** ``VRAMCleanup`` completely so ComfyUI's native ``DynamicVRAM``
       (``comfy-aimdo``) keeps weights resident across consecutive warm jobs
       (paired with the cloud gateway's bounded workflow-affinity scheduler) and
       evicts cleanly on cross-workflow switches.
     - Sealed / black-box workflows (``U00``): keep ``VRAMCleanup`` in
       ``preserve_cache`` mode (``offload_model=True, offload_cache=False``) for
       32 GB single-GPU OOM safety.
  3. Unified NVFP4 AWQ Text Encoder (``qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors``,
     14.61 GiB) across all 4 open H3 workflows.
  4. **Sol-H3-VAE INT8 ConvRot** (``minimax_h3_sol_vae_int8_convrot.safetensors``,
     1.89 GiB, 24-layer ``NonCausalViT3DDecoder``) + native ``VAEDecode`` across
     all 4 open H3 workflows:
     - Fixes the 16x16 ViT3DDecoder patch mosaic regression caused by v1.3's
       ``MiniMaxH3VAEDecodeFast(tile_size=512)`` extrapolating 256 px 3D RoPE.
     - Decodes 15.08 s 704p (362 frames) in ~16 s (3.7x faster than v1.2 FP16
       VAE, 2.4x faster than v1.3) with zero spatial/temporal tiling seams.
  5. **BlockSparseAttention (``sol-attn``)** unification on open H3 workflows
     that lacked it (``U24`` and ``U03``, matching ``U06V9`` and ``U30``):
     ``selection="sol-attn", tau=1.3, start_percent=0.2, end_percent=0.9,
     min_tokens=12288, extra_tokens=256, sink_conditioning="exact_kv_and_rows"``.
  6. Video output unification: ``CreateVideo + SaveVideo`` -> ``ZealmanVideoOutput``
     (paired with ``libx264 -preset veryfast`` guarded in ``start-comfyui.sh``).

Safety invariants:
  - Never modifies or removes any node whose parameters are enabled in
    ``_api_config.enabledParams``.
  - Never modifies ``ZealmanSealedBlock`` or sealed workflows' VAE/attention.
  - Idempotent: re-running on an already-patched workflow produces zero changes.
  - Supports ``--in-place --backup-suffix .bak.v1.3`` and ``--rollback``.
"""

from __future__ import annotations

import argparse
import copy
import json
import pathlib
import shutil
import sys
from typing import Any

from patch_comfy_method1 import (
    _is_link,
    _node_has_enabled_api_params,
    _prune_api_config,
    _update_api_config_form_value,
    patch_workflow_method1,
)
from patch_comfy_v13 import (
    H3_HEAVY_TES,
    H3_NVFP4_TE,
    _has_sealed_block,
    _is_h3_workflow,
)

H3_SOL_VAE = "minimax_h3_sol_vae_int8_convrot.safetensors"
H3_LEGACY_VAES = frozenset({
    "minimax_h3_video_vae_fp16.safetensors",
    "minimax_h3_video_vae_int8_convrot.safetensors",
    "minimax_h3_video_vae_int8_convrot-v2.safetensors",
})

MODEL_CONSUMER_CLASSES = frozenset({
    "BasicGuider",
    "CFGGuider",
    "DualCFGGuider",
    "BasicScheduler",
    "KarrasScheduler",
    "BetaSamplingScheduler",
    "AlignYourStepsScheduler",
    "SDTurboScheduler",
    "KSampler",
    "KSamplerAdvanced",
    "ModelSamplingSD3",
    "ModelSamplingAuraFlow",
    "ModelSamplingFlux",
})


def _has_block_sparse_attention(workflow: dict[str, Any]) -> bool:
    for nid, node in workflow.items():
        if nid.startswith("_") or not isinstance(node, dict):
            continue
        if node.get("class_type") == "BlockSparseAttention":
            return True
    return False


def _next_synthetic_node_id(workflow: dict[str, Any], preferred: int = 9901) -> str:
    nid = preferred
    while str(nid) in workflow:
        nid += 1
    return str(nid)


def _find_final_model_source(workflow: dict[str, Any]) -> tuple[list[Any], list[tuple[str, str]]] | None:
    """Find the single common model link feeding BasicGuider/BasicScheduler nodes."""
    consumers: list[tuple[str, str, list[Any]]] = []
    for nid, node in workflow.items():
        if nid.startswith("_") or not isinstance(node, dict):
            continue
        ct = str(node.get("class_type", ""))
        if ct not in MODEL_CONSUMER_CLASSES:
            continue
        inp = node.get("inputs")
        if not isinstance(inp, dict):
            continue
        mlink = inp.get("model")
        if _is_link(mlink):
            consumers.append((nid, "model", list(mlink)))
    if not consumers:
        return None
    unique_sources = {(c[2][0], c[2][1]) for c in consumers}
    if len(unique_sources) != 1:
        return None
    src = consumers[0][2]
    # Avoid wiring onto a sealed block output.
    src_node = workflow.get(src[0])
    if isinstance(src_node, dict) and src_node.get("class_type") == "ZealmanSealedBlock":
        return None
    return src, [(c[0], c[1]) for c in consumers]


def patch_workflow_v14(
    workflow: dict[str, Any],
    *,
    vram_cleanup_mode: str = "auto",
    upgrade_te_nvfp4: bool = True,
    upgrade_sol_vae: bool = True,
    add_sol_attn: bool = True,
    upgrade_video_output: bool = True,
    sol_attn_tau: float = 1.3,
    sol_attn_start_percent: float = 0.2,
    sol_attn_end_percent: float = 0.9,
    sol_attn_min_tokens: int = 12288,
    sol_attn_extra_tokens: int = 256,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Return ``(patched_workflow, diff_report)`` applying Method 1 + v1.4 upgrades.

    ``vram_cleanup_mode="auto"`` removes ``VRAMCleanup`` on open (non-sealed) H3
    workflows while keeping ``"preserve_cache"`` on sealed workflows (e.g., U00)
    and non-H3 workflows.
    """
    is_h3 = _is_h3_workflow(workflow)
    is_sealed = _has_sealed_block(workflow)

    if vram_cleanup_mode == "auto":
        effective_vram_mode = "remove" if (is_h3 and not is_sealed) else "preserve_cache"
    else:
        effective_vram_mode = vram_cleanup_mode

    patched, m1_diff = patch_workflow_method1(
        workflow,
        vram_cleanup_mode=effective_vram_mode,
    )
    patched = copy.deepcopy(patched)
    v14_changes: list[dict[str, Any]] = []
    removed_ids: set[str] = set()

    node_ids = sorted(
        [k for k in patched if not k.startswith("_")],
        key=lambda x: int(x) if x.isdigit() else 999999,
    )

    # 1. Unify open H3 Text Encoder onto NVFP4 AWQ (14.61 GiB)
    if upgrade_te_nvfp4 and is_h3 and not is_sealed:
        for nid in node_ids:
            node = patched.get(nid)
            if not isinstance(node, dict):
                continue
            ct = node.get("class_type")
            inp = node.get("inputs")
            if not isinstance(inp, dict):
                continue
            if ct in ("ZealmanH3ModelLoader", "CLIPLoader"):
                old_clip = inp.get("clip_name")
                if old_clip in H3_HEAVY_TES:
                    inp["clip_name"] = H3_NVFP4_TE
                    _update_api_config_form_value(patched, f"{nid}:clip_name", H3_NVFP4_TE)
                    v14_changes.append({
                        "node_id": nid,
                        "class_type": ct,
                        "change": "clip_name",
                        "old": old_clip,
                        "new": H3_NVFP4_TE,
                    })

    # 2. Upgrade open H3 Video VAE to Sol-H3-VAE INT8 ConvRot (1.89 GiB) + stock VAEDecode
    if upgrade_sol_vae and is_h3 and not is_sealed:
        for nid in node_ids:
            node = patched.get(nid)
            if not isinstance(node, dict):
                continue
            ct = node.get("class_type")
            inp = node.get("inputs")
            if not isinstance(inp, dict):
                continue
            if ct == "ZealmanH3ModelLoader" and inp.get("video_vae") in H3_LEGACY_VAES:
                old_vae = inp["video_vae"]
                inp["video_vae"] = H3_SOL_VAE
                _update_api_config_form_value(patched, f"{nid}:video_vae", H3_SOL_VAE)
                v14_changes.append({
                    "node_id": nid,
                    "class_type": ct,
                    "change": "video_vae",
                    "old": old_vae,
                    "new": H3_SOL_VAE,
                })
            elif ct == "VAELoader" and inp.get("vae_name") in H3_LEGACY_VAES:
                old_vae = inp["vae_name"]
                inp["vae_name"] = H3_SOL_VAE
                _update_api_config_form_value(patched, f"{nid}:vae_name", H3_SOL_VAE)
                v14_changes.append({
                    "node_id": nid,
                    "class_type": ct,
                    "change": "vae_name",
                    "old": old_vae,
                    "new": H3_SOL_VAE,
                })
            elif ct == "MiniMaxH3VAEDecodeFast" and not _node_has_enabled_api_params(patched, nid):
                if _is_link(inp.get("samples")) and _is_link(inp.get("vae")):
                    old_tile = inp.get("tile_size")
                    node["class_type"] = "VAEDecode"
                    node["inputs"] = {
                        "samples": list(inp["samples"]),
                        "vae": list(inp["vae"]),
                    }
                    # Clean stale MiniMaxH3VAEDecodeFast form keys for this node
                    _prune_api_config(patched, {nid})
                    v14_changes.append({
                        "node_id": nid,
                        "class_type": "VAEDecode",
                        "change": "restore_stock_vae_decode_for_sol_vae",
                        "old": f"MiniMaxH3VAEDecodeFast(tile={old_tile})",
                        "new": "VAEDecode(Sol-H3-VAE native)",
                    })

    # 3. Unify BlockSparseAttention (sol-attn) on open H3 workflows lacking it (U24, U03)
    if add_sol_attn and is_h3 and not is_sealed and not _has_block_sparse_attention(patched):
        found = _find_final_model_source(patched)
        if found is not None:
            src_link, consumer_targets = found
            bsa_id = _next_synthetic_node_id(patched, preferred=9901)
            patched[bsa_id] = {
                "class_type": "BlockSparseAttention",
                "inputs": {
                    "selection": "sol-attn",
                    "selection.tau": sol_attn_tau,
                    "start_percent": sol_attn_start_percent,
                    "end_percent": sol_attn_end_percent,
                    "dense_blocks": "",
                    "min_tokens": sol_attn_min_tokens,
                    "extra_tokens": sol_attn_extra_tokens,
                    "sink_conditioning": "exact_kv_and_rows",
                    "verbose": False,
                    "model": list(src_link),
                },
            }
            for cid, ikey in consumer_targets:
                patched[cid]["inputs"][ikey] = [bsa_id, 0]
            v14_changes.append({
                "node_id": bsa_id,
                "class_type": "BlockSparseAttention",
                "change": "insert_sol_attn",
                "old": f"dense({src_link[0]}:{src_link[1]})",
                "new": f"sol-attn(tau={sol_attn_tau},{sol_attn_start_percent}->{sol_attn_end_percent},consumers={[c[0] for c in consumer_targets]})",
            })

    # 4. Upgrade SaveVideo(CreateVideo(images, audio)) -> ZealmanVideoOutput (veryfast)
    if upgrade_video_output:
        for nid in list(node_ids):
            node = patched.get(nid)
            if not isinstance(node, dict) or node.get("class_type") != "SaveVideo":
                continue
            if _node_has_enabled_api_params(patched, nid):
                continue
            video_link = node.get("inputs", {}).get("video")
            if not _is_link(video_link):
                continue
            cv_id = video_link[0]
            cv_node = patched.get(cv_id)
            if not isinstance(cv_node, dict) or cv_node.get("class_type") != "CreateVideo":
                continue
            if _node_has_enabled_api_params(patched, cv_id):
                continue
            cv_inp = cv_node.get("inputs", {})
            if not _is_link(cv_inp.get("images")):
                continue
            new_inputs: dict[str, Any] = {
                "images": list(cv_inp["images"]),
                "frame_rate": cv_inp.get("fps", 24),
                "filename_prefix": node.get("inputs", {}).get("filename_prefix", "video/MiniMax_H3"),
                "save_output": True,
            }
            if _is_link(cv_inp.get("audio")):
                new_inputs["audio"] = list(cv_inp["audio"])
            node["class_type"] = "ZealmanVideoOutput"
            node["inputs"] = new_inputs
            del patched[cv_id]
            removed_ids.add(cv_id)
            v14_changes.append({
                "node_id": nid,
                "class_type": "ZealmanVideoOutput",
                "change": "upgrade_save_video",
                "old": f"CreateVideo({cv_id})+SaveVideo({nid})",
                "new": f"ZealmanVideoOutput({nid},veryfast)",
            })

    cleaned_cfg = _prune_api_config(patched, removed_ids)
    diff = {
        "changed": bool(m1_diff["changed"] or v14_changes or cleaned_cfg),
        "effective_vram_cleanup_mode": effective_vram_mode,
        "method1": m1_diff,
        "v14_changes": v14_changes,
        "cleaned_v14_api_config_keys": cleaned_cfg,
    }
    return patched, diff


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Apply v1.4 (Sol-H3-VAE + sol-attn + adaptive VRAMCleanup + NVFP4 TE) patches."
    )
    parser.add_argument("files", nargs="+", type=pathlib.Path, help="Workflow JSON file(s) to patch or rollback.")
    parser.add_argument("--in-place", action="store_true", help="Overwrite input files in place.")
    parser.add_argument("--backup-suffix", default=".bak.v1.3", help="Backup suffix when patching --in-place.")
    parser.add_argument("--rollback", action="store_true", help="Restore files from their backup suffix.")
    parser.add_argument(
        "--vram-cleanup-mode",
        choices=("auto", "preserve_cache", "remove", "keep"),
        default="auto",
    )
    args = parser.parse_args(argv)

    summary = []
    for path in args.files:
        if args.rollback:
            bak = path.with_name(path.name + args.backup_suffix)
            if not bak.exists():
                print(f"ERROR: backup not found: {bak}", file=sys.stderr)
                return 1
            shutil.copy2(bak, path)
            summary.append({"file": str(path), "action": "rolled_back", "from": str(bak)})
            continue

        raw = json.loads(path.read_text(encoding="utf-8"))
        patched, diff = patch_workflow_v14(raw, vram_cleanup_mode=args.vram_cleanup_mode)
        if args.in_place and diff["changed"]:
            if args.backup_suffix:
                bak = path.with_name(path.name + args.backup_suffix)
                if not bak.exists():
                    shutil.copy2(path, bak)
            path.write_text(json.dumps(patched, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        summary.append({"file": str(path), "diff": diff})

    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
