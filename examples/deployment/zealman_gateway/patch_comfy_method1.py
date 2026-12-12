#!/usr/bin/env python3
"""Method 1 (Zero-Quality-Loss) ComfyUI Workflow Patcher for Single-GPU RTX 5090.

Implements Method 1 from ``docs/inference/performance_reports/00-单卡视频生成提速方案与实施指南.md``
with empirically verified 32 GB single-GPU OOM protection:

  1. Remove ``ModelPreviewOverrideKJ`` (per-step ``taeh3.safetensors`` latent preview
     decoding & WebSocket encoding in headless API mode).
  2. Remove ``RAMCleanup`` (stops 3x OS file-cache / process-memory purges that destroy
     90 GiB host RAM & page cache reuse).
  3. Remove low-VRAM slicing nodes (``MiniMaxLowVRAMAttention``, ``MiniMaxChunkFeedForward``)
     that attach 50 per-block object patches (causing compiler graph breaks) and split
     FFN/attention GEMMs into chunks unnecessary on a 32 GB RTX 5090.
  4. Govern ``VRAMCleanup`` via ``vram_cleanup_mode``:
       - ``"preserve_cache"`` (DEFAULT, production-safe on 32 GB mixed-workflow single GPU):
         converts ``VRAMCleanup(offload_model=True, offload_cache=True)`` into
         ``VRAMCleanup(offload_model=True, offload_cache=False)``. This still offloads GPU
         weights cleanly back to 75.7 GiB pinned host RAM (preventing cross-workflow OOM
         when a heavy multi-reference 25.9 GB TE job arrives next), while disabling the
         destructive ``PromptServer.instance.prompt_queue.set_flag("free_memory", True)``
         call that wipes ComfyUI's entire node execution cache after every prompt.
       - ``"remove"``: removes ``VRAMCleanup`` completely (for dedicated single-model cards
         or after NVFP4 TE + gateway model-affinity scheduling is deployed).
       - ``"keep"``: leaves ``VRAMCleanup`` untouched.

Safety invariants:
  - Never removes any node whose parameters are exposed in ``_api_config.enabledParams`` as ``True``.
  - Prunes stale disabled keys for removed nodes from ``_api_config`` metadata maps.
  - Idempotent: re-running on an already-patched workflow produces zero changes.
  - Supports ``--in-place --backup-suffix .bak.v1.1`` and ``--rollback``.
"""

from __future__ import annotations

import argparse
import copy
import json
import pathlib
import shutil
import sys
from typing import Any

PREVIEW_CLASSES = frozenset({"ModelPreviewOverrideKJ"})
RAM_CLEANUP_CLASSES = frozenset({"RAMCleanup"})
VRAM_CLEANUP_CLASSES = frozenset({"VRAMCleanup"})
LOW_VRAM_CLASSES = frozenset({"MiniMaxLowVRAMAttention", "MiniMaxChunkFeedForward"})
API_CONFIG_DICT_KEYS = ("customLabels", "enabledParams", "formValues", "apiNames")


def _upstream_input_key(class_type: str) -> str:
    if class_type in RAM_CLEANUP_CLASSES or class_type in VRAM_CLEANUP_CLASSES:
        return "anything"
    return "model"


def _is_link(value: Any) -> bool:
    return (
        isinstance(value, list)
        and len(value) == 2
        and isinstance(value[0], str)
        and isinstance(value[1], int)
    )


def _node_has_enabled_api_params(workflow: dict[str, Any], node_id: str) -> list[str]:
    cfg = workflow.get("_api_config")
    if not isinstance(cfg, dict):
        return []
    enabled = cfg.get("enabledParams")
    if not isinstance(enabled, dict):
        return []
    prefix = f"{node_id}:"
    return [k for k, v in enabled.items() if k.startswith(prefix) and bool(v)]


def _rewire_consumers(
    workflow: dict[str, Any],
    removed_id: str,
    replacement_link: list[Any],
) -> list[dict[str, Any]]:
    rewired: list[dict[str, Any]] = []
    for cid, cnode in workflow.items():
        if cid.startswith("_") or not isinstance(cnode, dict):
            continue
        inputs = cnode.get("inputs")
        if not isinstance(inputs, dict):
            continue
        for key, val in list(inputs.items()):
            if _is_link(val) and val[0] == removed_id and val[1] == 0:
                inputs[key] = list(replacement_link)
                rewired.append({
                    "consumer_node": cid,
                    "consumer_class": cnode.get("class_type"),
                    "input_key": key,
                    "old_link": [removed_id, 0],
                    "new_link": list(replacement_link),
                })
    return rewired


def _prune_api_config(workflow: dict[str, Any], removed_ids: set[str]) -> list[str]:
    cfg = workflow.get("_api_config")
    if not isinstance(cfg, dict) or not removed_ids:
        return []
    cleaned: list[str] = []
    prefixes = tuple(f"{nid}:" for nid in removed_ids)
    for map_key in API_CONFIG_DICT_KEYS:
        mapping = cfg.get(map_key)
        if not isinstance(mapping, dict):
            continue
        for k in list(mapping.keys()):
            if k.startswith(prefixes) or k in removed_ids:
                del mapping[k]
                cleaned.append(f"{map_key}.{k}")
    return cleaned


def _update_api_config_form_value(workflow: dict[str, Any], key: str, value: Any) -> None:
    cfg = workflow.get("_api_config")
    if not isinstance(cfg, dict):
        return
    form_values = cfg.get("formValues")
    if isinstance(form_values, dict) and key in form_values:
        form_values[key] = value


def patch_workflow_method1(
    workflow: dict[str, Any],
    *,
    remove_preview_override: bool = True,
    remove_ram_cleanup: bool = True,
    remove_low_vram_slicing: bool = True,
    vram_cleanup_mode: str = "preserve_cache",
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Return ``(patched_workflow, diff_report)`` without mutating ``workflow``.

    ``vram_cleanup_mode`` must be one of ``"preserve_cache"`` (default), ``"remove"``, or ``"keep"``.
    """
    if vram_cleanup_mode not in ("preserve_cache", "remove", "keep"):
        raise ValueError(f"Unsupported vram_cleanup_mode: {vram_cleanup_mode!r}")

    patched = copy.deepcopy(workflow)
    target_remove_classes: set[str] = set()
    if remove_preview_override:
        target_remove_classes |= PREVIEW_CLASSES
    if remove_ram_cleanup:
        target_remove_classes |= RAM_CLEANUP_CLASSES
    if remove_low_vram_slicing:
        target_remove_classes |= LOW_VRAM_CLASSES
    if vram_cleanup_mode == "remove":
        target_remove_classes |= VRAM_CLEANUP_CLASSES

    removed_nodes: list[dict[str, Any]] = []
    modified_nodes: list[dict[str, Any]] = []
    skipped_nodes: list[dict[str, Any]] = []
    all_rewired: list[dict[str, Any]] = []
    removed_ids: set[str] = set()

    # Step 1: Remove targeted bypassable nodes until fixed point (handles chains cleanly).
    changed = True
    while changed:
        changed = False
        for nid in sorted(
            [k for k in patched if not k.startswith("_")],
            key=lambda x: int(x) if x.isdigit() else 999999,
        ):
            node = patched.get(nid)
            if not isinstance(node, dict):
                continue
            ct = str(node.get("class_type", ""))
            if ct not in target_remove_classes:
                continue

            enabled_hits = _node_has_enabled_api_params(patched, nid)
            if enabled_hits:
                if not any(s["node_id"] == nid for s in skipped_nodes):
                    skipped_nodes.append({
                        "node_id": nid,
                        "class_type": ct,
                        "reason": f"exposed in _api_config.enabledParams: {enabled_hits}",
                    })
                continue

            up_key = _upstream_input_key(ct)
            upstream_link = node.get("inputs", {}).get(up_key)
            if not _is_link(upstream_link):
                if not any(s["node_id"] == nid for s in skipped_nodes):
                    skipped_nodes.append({
                        "node_id": nid,
                        "class_type": ct,
                        "reason": f"missing upstream link input '{up_key}'",
                    })
                continue

            rewired = _rewire_consumers(patched, nid, upstream_link)
            del patched[nid]
            removed_ids.add(nid)
            removed_nodes.append({
                "node_id": nid,
                "class_type": ct,
                "upstream_link": list(upstream_link),
                "rewired_count": len(rewired),
            })
            all_rewired.extend(rewired)
            changed = True

    # Step 2: In "preserve_cache" mode, keep VRAMCleanup(offload_model=True) for cross-workflow
    # OOM safety but flip offload_cache=False so ComfyUI execution cache is NOT wiped every job.
    if vram_cleanup_mode == "preserve_cache":
        for nid in sorted(
            [k for k in patched if not k.startswith("_")],
            key=lambda x: int(x) if x.isdigit() else 999999,
        ):
            node = patched.get(nid)
            if not isinstance(node, dict) or node.get("class_type") != "VRAMCleanup":
                continue
            inputs = node.get("inputs")
            if not isinstance(inputs, dict):
                continue
            if inputs.get("offload_cache") is not False:
                old_val = inputs.get("offload_cache")
                inputs["offload_cache"] = False
                _update_api_config_form_value(patched, f"{nid}:offload_cache", False)
                modified_nodes.append({
                    "node_id": nid,
                    "class_type": "VRAMCleanup",
                    "field": "offload_cache",
                    "old_value": old_val,
                    "new_value": False,
                    "rationale": "preserve ComfyUI execution cache while keeping GPU model offload for OOM safety",
                })

    cleaned_cfg = _prune_api_config(patched, removed_ids)

    diff = {
        "changed": bool(removed_nodes or modified_nodes or cleaned_cfg),
        "vram_cleanup_mode": vram_cleanup_mode,
        "removed_nodes": removed_nodes,
        "modified_nodes": modified_nodes,
        "skipped_nodes": skipped_nodes,
        "rewired_edges": all_rewired,
        "cleaned_api_config_keys": cleaned_cfg,
    }
    return patched, diff


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Apply Method 1 zero-loss patch to ComfyUI API workflow JSONs.")
    parser.add_argument("files", nargs="+", type=pathlib.Path, help="Workflow JSON file(s) to patch or rollback.")
    parser.add_argument("--output-dir", type=pathlib.Path, help="Write patched copies into this directory.")
    parser.add_argument("--in-place", action="store_true", help="Patch files in place (creates backup first).")
    parser.add_argument("--backup-suffix", default=".bak.v1.1", help="Backup suffix for --in-place / --rollback.")
    parser.add_argument("--rollback", action="store_true", help="Restore files from backup suffix.")
    parser.add_argument(
        "--vram-cleanup-mode",
        choices=("preserve_cache", "remove", "keep"),
        default="preserve_cache",
        help="How to handle VRAMCleanup nodes (default: preserve_cache).",
    )
    parser.add_argument("--keep-preview", action="store_true", help="Keep ModelPreviewOverrideKJ.")
    parser.add_argument("--keep-ram-cleanup", action="store_true", help="Keep RAMCleanup.")
    parser.add_argument("--keep-low-vram", action="store_true", help="Keep MiniMaxChunkFeedForward/LowVRAMAttention.")
    parser.add_argument("--dry-run", action="store_true", help="Print JSON diff summary without writing files.")
    args = parser.parse_args(argv)

    summary: list[dict[str, Any]] = []
    for path in args.files:
        if args.rollback:
            bak = path.with_name(path.name + args.backup_suffix)
            if not bak.exists():
                print(f"ERROR: backup not found: {bak}", file=sys.stderr)
                return 1
            if not args.dry_run:
                shutil.copy2(bak, path)
            summary.append({"file": str(path), "action": "rollback", "backup": str(bak)})
            continue

        raw = json.loads(path.read_text(encoding="utf-8"))
        patched, diff = patch_workflow_method1(
            raw,
            remove_preview_override=not args.keep_preview,
            remove_ram_cleanup=not args.keep_ram_cleanup,
            remove_low_vram_slicing=not args.keep_low_vram,
            vram_cleanup_mode=args.vram_cleanup_mode,
        )
        entry = {"file": str(path), "diff": diff}
        if not args.dry_run and diff["changed"]:
            if args.in_place:
                bak = path.with_name(path.name + args.backup_suffix)
                if not bak.exists():
                    shutil.copy2(path, bak)
                tmp = path.with_name(path.name + ".tmp")
                tmp.write_text(json.dumps(patched, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                tmp.replace(path)
                entry["backup"] = str(bak)
            elif args.output_dir:
                args.output_dir.mkdir(parents=True, exist_ok=True)
                out_path = args.output_dir / path.name
                out_path.write_text(json.dumps(patched, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                entry["output"] = str(out_path)
        summary.append(entry)

    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
