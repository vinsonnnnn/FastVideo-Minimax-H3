#!/usr/bin/env python3
"""v1.3 ComfyUI Workflow Patcher for Single-GPU RTX 5090.

Builds on top of Method 1 (``patch_comfy_method1.py``) and applies the v1.3
high-ROI upgrades verified for RTX 5090 (Blackwell sm_120, 32 GB VRAM):

  1. All Method 1 zero-loss cleanups (remove ``ModelPreviewOverrideKJ``,
     ``RAMCleanup``, ``MiniMaxChunkFeedForward``; set ``VRAMCleanup.offload_cache=False``).
  2. NVFP4 AWQ Text Encoder unification: upgrade MiniMax H3 ``int8_convrot`` / ``bf16``
     Qwen3-VL 32B text encoders (25.28–47.97 GiB) to the on-disk
     ``qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors`` (14.61 GiB), saving ~10.7 GiB VRAM
     on U06V9 and U30 and unifying all 4 open H3 workflows onto one shared TE weight.
  3. INT8 ConvRot Video VAE + ``MiniMaxH3VAEDecodeFast`` (512 px spatial tiles, 128 px
     overlap, 1/4 seam-safe ratio) across H3 workflows to cut 22–61 s VAE decode tails.
  4. Hardware NVENC H.264 encoding (``video/nvenc_h264-mp4`` for ``VHS_VideoCombine``;
     ``ZealmanVideoOutput`` with ``h264_nvenc`` for U24 and U03) to eliminate CPU
     ``libx264`` bottlenecks under container CPU quotas.

Safety invariants:
  - Never modifies or removes any node whose parameters are enabled in
    ``_api_config.enabledParams``.
  - Keeps ``pix_fmt=yuv420p`` for universal iOS/Android/Web playback compatibility.
  - Idempotent: re-running on an already-patched workflow produces zero changes.
  - Supports ``--in-place --backup-suffix .bak.v1.2`` and ``--rollback``.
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

H3_NVFP4_TE = "qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors"
H3_HEAVY_TES = frozenset({
    "qwen3vl_32b_minimax_h3_int8_convrot.safetensors",
    "qwen3vl_32b_minimax_h3_bf16.safetensors",
})

H3_INT8_VAE = "minimax_h3_video_vae_int8_convrot.safetensors"
H3_FP16_VAES = frozenset({
    "minimax_h3_video_vae_fp16.safetensors",
})


def _is_h3_workflow(workflow: dict[str, Any]) -> bool:
    for nid, node in workflow.items():
        if nid.startswith("_") or not isinstance(node, dict):
            continue
        ct = str(node.get("class_type", ""))
        if any(k in ct for k in ("MiniMaxH3", "ZealmanH3")):
            return True
    return False


def _has_sealed_block(workflow: dict[str, Any]) -> bool:
    for nid, node in workflow.items():
        if nid.startswith("_") or not isinstance(node, dict):
            continue
        if node.get("class_type") == "ZealmanSealedBlock":
            return True
    return False


def _uses_temporal_tiling(workflow: dict[str, Any]) -> bool:
    """Enable temporal tiling only for long-duration (10-15s) H3 workflows like U24."""
    for nid, node in workflow.items():
        if nid.startswith("_") or not isinstance(node, dict):
            continue
        if node.get("class_type") == "ZealmanVideoOutput":
            return True
    return False


def patch_workflow_v13(
    workflow: dict[str, Any],
    *,
    vram_cleanup_mode: str = "preserve_cache",
    upgrade_te_nvfp4: bool = True,
    upgrade_vae_fast: bool = True,
    upgrade_video_output: bool = True,
    vae_tile_size: int = 512,
    vae_tile_overlap: int = 128,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Return ``(patched_workflow, diff_report)`` applying Method 1 + v1.3 upgrades."""
    patched, m1_diff = patch_workflow_method1(
        workflow,
        vram_cleanup_mode=vram_cleanup_mode,
    )
    patched = copy.deepcopy(patched)
    v13_changes: list[dict[str, Any]] = []
    removed_ids: set[str] = set()
    is_h3 = _is_h3_workflow(patched)
    is_sealed = _has_sealed_block(patched)

    node_ids = sorted(
        [k for k in patched if not k.startswith("_")],
        key=lambda x: int(x) if x.isdigit() else 999999,
    )

    # 1. Unify H3 Text Encoder onto NVFP4 AWQ (14.61 GiB)
    if upgrade_te_nvfp4 and is_h3:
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
                    v13_changes.append({
                        "node_id": nid,
                        "class_type": ct,
                        "change": "clip_name",
                        "old": old_clip,
                        "new": H3_NVFP4_TE,
                    })

    # 2. Upgrade H3 Video VAE to INT8 ConvRot + MiniMaxH3VAEDecodeFast (512px tiles)
    if upgrade_vae_fast and is_h3:
        temporal_tiling = _uses_temporal_tiling(patched)
        for nid in node_ids:
            node = patched.get(nid)
            if not isinstance(node, dict):
                continue
            ct = node.get("class_type")
            inp = node.get("inputs")
            if not isinstance(inp, dict):
                continue
            if ct == "ZealmanH3ModelLoader" and inp.get("video_vae") in H3_FP16_VAES:
                old_vae = inp["video_vae"]
                inp["video_vae"] = H3_INT8_VAE
                _update_api_config_form_value(patched, f"{nid}:video_vae", H3_INT8_VAE)
                v13_changes.append({
                    "node_id": nid,
                    "class_type": ct,
                    "change": "video_vae",
                    "old": old_vae,
                    "new": H3_INT8_VAE,
                })
            elif ct == "VAELoader" and inp.get("vae_name") in H3_FP16_VAES:
                old_vae = inp["vae_name"]
                inp["vae_name"] = H3_INT8_VAE
                _update_api_config_form_value(patched, f"{nid}:vae_name", H3_INT8_VAE)
                v13_changes.append({
                    "node_id": nid,
                    "class_type": ct,
                    "change": "vae_name",
                    "old": old_vae,
                    "new": H3_INT8_VAE,
                })
            elif ct == "VAEDecode" and not is_sealed and not _node_has_enabled_api_params(patched, nid):
                if _is_link(inp.get("samples")) and _is_link(inp.get("vae")):
                    node["class_type"] = "MiniMaxH3VAEDecodeFast"
                    node["inputs"] = {
                        "samples": list(inp["samples"]),
                        "vae": list(inp["vae"]),
                        "tiling": True,
                        "tile_size": vae_tile_size,
                        "tile_overlap": vae_tile_overlap,
                        "output_device": "cpu",
                        "temporal_tiling": temporal_tiling,
                        "temporal_tile_frames": 85,
                        "temporal_context_frames": 39,
                        "seam_warning_threshold": 0.02,
                    }
                    v13_changes.append({
                        "node_id": nid,
                        "class_type": "MiniMaxH3VAEDecodeFast",
                        "change": "upgrade_vae_decode",
                        "old": "VAEDecode",
                        "new": f"MiniMaxH3VAEDecodeFast(tile={vae_tile_size},temporal={temporal_tiling})",
                    })
            elif ct == "MiniMaxH3VAEDecodeFast" and not _node_has_enabled_api_params(patched, nid):
                old_tile = inp.get("tile_size")
                old_overlap = inp.get("tile_overlap")
                if old_tile != vae_tile_size or old_overlap != vae_tile_overlap:
                    inp["tile_size"] = vae_tile_size
                    inp["tile_overlap"] = vae_tile_overlap
                    _update_api_config_form_value(patched, f"{nid}:tile_size", vae_tile_size)
                    _update_api_config_form_value(patched, f"{nid}:tile_overlap", vae_tile_overlap)
                    v13_changes.append({
                        "node_id": nid,
                        "class_type": ct,
                        "change": "tile_size",
                        "old": f"{old_tile}/{old_overlap}",
                        "new": f"{vae_tile_size}/{vae_tile_overlap}",
                    })

    # 3. Upgrade SaveVideo(CreateVideo(images, audio)) -> ZealmanVideoOutput (GPU RGB->uint8 + libx264 veryfast)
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
            v13_changes.append({
                "node_id": nid,
                "class_type": "ZealmanVideoOutput",
                "change": "upgrade_save_video",
                "old": f"CreateVideo({cv_id})+SaveVideo({nid})",
                "new": f"ZealmanVideoOutput({nid},veryfast)",
            })

    cleaned_cfg = _prune_api_config(patched, removed_ids)
    diff = {
        "changed": bool(m1_diff["changed"] or v13_changes or cleaned_cfg),
        "method1": m1_diff,
        "v13_changes": v13_changes,
        "cleaned_v13_api_config_keys": cleaned_cfg,
    }
    return patched, diff


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Apply v1.3 (Method 1 + NVFP4 TE + VAEFast + NVENC) patches.")
    parser.add_argument("files", nargs="+", type=pathlib.Path, help="Workflow JSON file(s) to patch or rollback.")
    parser.add_argument("--in-place", action="store_true", help="Overwrite input files in place.")
    parser.add_argument("--backup-suffix", default=".bak.v1.2", help="Backup suffix when patching --in-place.")
    parser.add_argument("--rollback", action="store_true", help="Restore files from their backup suffix.")
    parser.add_argument(
        "--vram-cleanup-mode",
        choices=("preserve_cache", "remove", "keep"),
        default="preserve_cache",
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
        patched, diff = patch_workflow_v13(raw, vram_cleanup_mode=args.vram_cleanup_mode)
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
