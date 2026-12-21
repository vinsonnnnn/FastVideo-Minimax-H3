#!/usr/bin/env python3
"""Unit tests for patch_comfy_v14.py."""

from __future__ import annotations

import copy
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from patch_comfy_v14 import H3_NVFP4_TE, H3_SOL_VAE, patch_workflow_v14


def test_u24_open_h3_full_v14_upgrade_and_idempotency():
    wf = {
        "258": {
            "class_type": "ZealmanH3ModelLoader",
            "inputs": {
                "unet_name": "minimax/zealman-hybrid-turbo-int8.safetensors",
                "clip_name": "qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors",
                "video_vae": "minimax_h3_video_vae_int8_convrot.safetensors",
                "audio_vae": "minimax_h3_audio_vae_fp32.safetensors",
                "attention": "comfy kitchen attention",
            },
        },
        "136": {
            "class_type": "MiniMaxH3ReferenceToVideo",
            "inputs": {"clip": ["258", 1], "vae": ["258", 2], "audio_vae": ["258", 3]},
        },
        "124": {"class_type": "BasicScheduler", "inputs": {"model": ["258", 0], "steps": 8}},
        "261": {"class_type": "BasicGuider", "inputs": {"model": ["258", 0], "conditioning": ["136", 0]}},
        "231": {"class_type": "BasicGuider", "inputs": {"model": ["258", 0], "conditioning": ["136", 0]}},
        "175": {"class_type": "SamplerCustomAdvanced", "inputs": {"guider": ["231", 0]}},
        "177": {
            "class_type": "MiniMaxH3VAEDecodeFast",
            "inputs": {
                "samples": ["175", 1],
                "vae": ["258", 2],
                "tiling": True,
                "tile_size": 512,
                "tile_overlap": 128,
                "temporal_tiling": True,
            },
        },
        "266": {"class_type": "VRAMCleanup", "inputs": {"anything": ["177", 0], "offload_model": True, "offload_cache": False}},
        "180": {"class_type": "ZealmanVideoOutput", "inputs": {"images": ["266", 0], "frame_rate": 24}},
    }

    patched, diff = patch_workflow_v14(wf)
    assert diff["changed"] is True
    assert diff["effective_vram_cleanup_mode"] == "remove"
    assert "266" not in patched
    assert patched["180"]["inputs"]["images"] == ["177", 0]
    assert patched["258"]["inputs"]["video_vae"] == H3_SOL_VAE
    assert patched["177"]["class_type"] == "VAEDecode"
    assert patched["177"]["inputs"] == {"samples": ["175", 1], "vae": ["258", 2]}
    assert "9901" in patched
    assert patched["9901"]["class_type"] == "BlockSparseAttention"
    assert patched["9901"]["inputs"]["selection"] == "sol-attn"
    assert patched["9901"]["inputs"]["model"] == ["258", 0]
    for cid in ("124", "261", "231"):
        assert patched[cid]["inputs"]["model"] == ["9901", 0]

    patched2, diff2 = patch_workflow_v14(patched)
    assert diff2["changed"] is False
    assert patched2 == patched


def test_u06v9_keeps_existing_block_sparse_and_upgrades_te_and_sol_vae():
    wf = {
        "3939": {
            "class_type": "ZealmanH3ModelLoader",
            "inputs": {
                "clip_name": "qwen3vl_32b_minimax_h3_int8_convrot.safetensors",
                "video_vae": "minimax_h3_video_vae_int8_convrot.safetensors",
            },
        },
        "3968": {"class_type": "BlockSparseAttention", "inputs": {"selection": "sol-attn", "model": ["3939", 0]}},
        "100": {"class_type": "BasicGuider", "inputs": {"model": ["3968", 0]}},
        "3952": {"class_type": "VRAMCleanup", "inputs": {"anything": ["3977", 0], "offload_model": True, "offload_cache": True}},
        "3956": {
            "class_type": "MiniMaxH3VAEDecodeFast",
            "inputs": {"samples": ["3952", 0], "vae": ["3939", 2], "tile_size": 512, "tile_overlap": 128},
        },
        "3953": {"class_type": "VAEDecodeAudio", "inputs": {"samples": ["3952", 0], "vae": ["3939", 3]}},
    }

    patched, diff = patch_workflow_v14(wf)
    assert diff["changed"] is True
    assert patched["3939"]["inputs"]["clip_name"] == H3_NVFP4_TE
    assert patched["3939"]["inputs"]["video_vae"] == H3_SOL_VAE
    assert "3952" not in patched
    assert patched["3956"]["class_type"] == "VAEDecode"
    assert patched["3956"]["inputs"]["samples"] == ["3977", 0]
    assert patched["3953"]["inputs"]["samples"] == ["3977", 0]
    bsa_nodes = [k for k, v in patched.items() if isinstance(v, dict) and v.get("class_type") == "BlockSparseAttention"]
    assert bsa_nodes == ["3968"]

    patched2, diff2 = patch_workflow_v14(patched)
    assert diff2["changed"] is False
    assert patched2 == patched


def test_u03_standalone_loaders_and_save_video_upgrade():
    wf = {
        "128": {"class_type": "VAELoader", "inputs": {"vae_name": "minimax_h3_video_vae_fp16.safetensors"}},
        "129": {"class_type": "VAELoader", "inputs": {"vae_name": "minimax_h3_audio_vae_fp32.safetensors"}},
        "136": {"class_type": "CLIPLoader", "inputs": {"clip_name": "qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors"}},
        "139": {"class_type": "MiniMaxH3ImageToVideo", "inputs": {"clip": ["136", 0], "vae": ["128", 0]}},
        "149": {"class_type": "ModelAttentionBackend", "inputs": {"attention": "comfy kitchen attention", "model": ["144", 0]}},
        "133": {"class_type": "BasicScheduler", "inputs": {"model": ["149", 0]}},
        "135": {"class_type": "BasicGuider", "inputs": {"model": ["149", 0], "conditioning": ["139", 0]}},
        "147": {"class_type": "VRAMCleanup", "inputs": {"anything": ["134", 0], "offload_model": True, "offload_cache": False}},
        "131": {"class_type": "VAEDecode", "inputs": {"samples": ["147", 0], "vae": ["128", 0]}},
        "130": {"class_type": "VAEDecodeAudio", "inputs": {"samples": ["147", 0], "vae": ["129", 0]}},
        "138": {"class_type": "CreateVideo", "inputs": {"fps": 24, "images": ["131", 0], "audio": ["130", 0]}},
        "92": {"class_type": "SaveVideo", "inputs": {"filename_prefix": "video/MiniMax_H3", "video": ["138", 0]}},
    }

    patched, diff = patch_workflow_v14(wf)
    assert diff["changed"] is True
    assert patched["128"]["inputs"]["vae_name"] == H3_SOL_VAE
    assert "147" not in patched
    assert patched["131"]["class_type"] == "VAEDecode"
    assert patched["131"]["inputs"]["samples"] == ["134", 0]
    assert "138" not in patched
    assert patched["92"]["class_type"] == "ZealmanVideoOutput"
    assert patched["92"]["inputs"]["images"] == ["131", 0]
    assert patched["92"]["inputs"]["audio"] == ["130", 0]
    assert "9901" in patched
    assert patched["9901"]["inputs"]["model"] == ["149", 0]
    assert patched["133"]["inputs"]["model"] == ["9901", 0]
    assert patched["135"]["inputs"]["model"] == ["9901", 0]


def test_sealed_u00_keeps_preserve_cache_and_untouched_vae():
    wf = {
        "319": {"class_type": "ZealmanSealedBlock", "inputs": {"payload": "ZSB1:xxx"}},
        "303": {"class_type": "MiniMaxH3ReferenceToVideo", "inputs": {"clip": ["319", 1], "vae": ["319", 2]}},
        "313": {"class_type": "VRAMCleanup", "inputs": {"anything": ["106", 1], "offload_model": True, "offload_cache": True}},
        "109": {"class_type": "VAEDecode", "inputs": {"samples": ["313", 0], "vae": ["319", 2]}},
    }
    patched, diff = patch_workflow_v14(wf)
    assert diff["effective_vram_cleanup_mode"] == "preserve_cache"
    assert "313" in patched
    assert patched["313"]["inputs"]["offload_model"] is True
    assert patched["313"]["inputs"]["offload_cache"] is False
    assert patched["109"]["class_type"] == "VAEDecode"
    assert "9901" not in patched


def test_non_h3_ltx23_is_untouched():
    wf = {
        "318": {"class_type": "UNETLoader", "inputs": {"unet_name": "Ltx/ltx-2.3.safetensors"}},
        "319": {"class_type": "VAELoaderKJ", "inputs": {"vae_name": "LTX23_video_vae_bf16.safetensors"}},
    }
    orig = copy.deepcopy(wf)
    patched, diff = patch_workflow_v14(wf)
    assert diff["changed"] is False
    assert patched == orig


if __name__ == "__main__":
    test_u24_open_h3_full_v14_upgrade_and_idempotency()
    test_u06v9_keeps_existing_block_sparse_and_upgrades_te_and_sol_vae()
    test_u03_standalone_loaders_and_save_video_upgrade()
    test_sealed_u00_keeps_preserve_cache_and_untouched_vae()
    test_non_h3_ltx23_is_untouched()
    print("ALL 5 patch_comfy_v14 TESTS PASSED!")
