"""CPU-only unit tests for v1.3 ComfyUI workflow patcher and bounded model-affinity scheduling."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import patch_comfy_v13 as v13
import studio_gpu_pool as gpu_pool


def test_patch_u06v9_te_nvfp4_tile512_nvenc():
    wf = {
        "3939": {
            "class_type": "ZealmanH3ModelLoader",
            "inputs": {
                "clip_name": "qwen3vl_32b_minimax_h3_int8_convrot.safetensors",
                "video_vae": "minimax_h3_video_vae_int8_convrot.safetensors",
            },
        },
        "3950": {"class_type": "MiniMaxH3ReferenceToVideo", "inputs": {}},
        "3952": {"class_type": "VRAMCleanup", "inputs": {"offload_model": True, "offload_cache": True, "anything": ["3977", 0]}},
        "3956": {
            "class_type": "MiniMaxH3VAEDecodeFast",
            "inputs": {"samples": ["3952", 0], "vae": ["3939", 2], "tiling": True, "tile_size": 256, "tile_overlap": 64, "output_device": "cpu"},
        },
        "732": {
            "class_type": "VHS_VideoCombine",
            "inputs": {"format": "video/h264-mp4", "pix_fmt": "yuv420p", "crf": 16, "save_metadata": False, "images": ["3956", 0]},
        },
    }
    patched, diff = v13.patch_workflow_v13(wf)
    assert diff["changed"] is True
    assert patched["3939"]["inputs"]["clip_name"] == v13.H3_NVFP4_TE
    assert patched["3956"]["inputs"]["tile_size"] == 512
    assert patched["3956"]["inputs"]["tile_overlap"] == 128
    assert patched["732"]["inputs"]["format"] == "video/h264-mp4"
    # Idempotency
    patched2, diff2 = v13.patch_workflow_v13(patched)
    assert diff2["changed"] is False
    assert patched2 == patched


def test_patch_u03_vae_and_save_video():
    wf = {
        "128": {"class_type": "VAELoader", "inputs": {"vae_name": "minimax_h3_video_vae_fp16.safetensors"}},
        "136": {"class_type": "CLIPLoader", "inputs": {"clip_name": "qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors"}},
        "139": {"class_type": "MiniMaxH3ImageToVideo", "inputs": {}},
        "131": {"class_type": "VAEDecode", "inputs": {"samples": ["147", 0], "vae": ["128", 0]}},
        "130": {"class_type": "VAEDecodeAudio", "inputs": {"samples": ["147", 0], "vae": ["129", 0]}},
        "138": {"class_type": "CreateVideo", "inputs": {"fps": 24, "images": ["131", 0], "audio": ["130", 0]}},
        "92": {"class_type": "SaveVideo", "inputs": {"filename_prefix": "video/MiniMax_H3", "format": "auto", "codec": "auto", "video": ["138", 0]}},
        "_api_config": {"enabledParams": {"139:prompt": True}, "formValues": {}},
    }
    patched, diff = v13.patch_workflow_v13(wf)
    assert diff["changed"] is True
    assert patched["128"]["inputs"]["vae_name"] == v13.H3_INT8_VAE
    assert patched["131"]["class_type"] == "MiniMaxH3VAEDecodeFast"
    assert patched["131"]["inputs"]["tile_size"] == 512
    assert "138" not in patched
    assert patched["92"]["class_type"] == "ZealmanVideoOutput"
    assert patched["92"]["inputs"]["images"] == ["131", 0]
    assert patched["92"]["inputs"]["audio"] == ["130", 0]


def test_patch_ltx23_untouched_clip_vae_and_vhs():
    wf = {
        "296": {"class_type": "LTXVImgToVideoInplace", "inputs": {}},
        "317": {"class_type": "VAEDecodeTiled", "inputs": {"samples": ["446", 0], "vae": ["319", 0]}},
        "324": {"class_type": "DualCLIPLoader", "inputs": {"clip_name1": "gemma_3_12B_it_fp8_e4m3fn.safetensors"}},
        "380": {"class_type": "VHS_VideoCombine", "inputs": {"format": "video/h264-mp4", "pix_fmt": "yuv420p", "crf": 19}},
    }
    patched, diff = v13.patch_workflow_v13(wf)
    assert diff["changed"] is False
    assert patched["317"]["class_type"] == "VAEDecodeTiled"
    assert patched["324"]["inputs"]["clip_name1"] == "gemma_3_12B_it_fp8_e4m3fn.safetensors"
    assert patched["380"]["inputs"]["format"] == "video/h264-mp4"


def test_bounded_model_affinity_scheduler():
    fleet = gpu_pool.Fleet.__new__(gpu_pool.Fleet)
    fleet.last_workflow = {"primary": "API-U06V9-9图3音"}
    fleet.affinity_streak = {"primary": 1}

    now = 1000.0
    q = [
        {"id": "j1", "workflow": "API-U24-文武双修", "created_at": now - 20},
        {"id": "j2", "workflow": "API-U06V9-9图3音", "created_at": now - 10},
        {"id": "j3", "workflow": "API-U30", "created_at": now - 5},
    ]
    # Affinity promotes same-workflow j2 first while preserving order of others
    ordered = fleet.order_for_node("primary", q, now=now)
    assert [x["id"] for x in ordered] == ["j2", "j1", "j3"]

    # Starvation guard 1: head job waited >= AFFINITY_MAX_WAIT_SECONDS -> strict FIFO/RR
    q_old = [
        {"id": "j1", "workflow": "API-U24-文武双修", "created_at": now - gpu_pool.AFFINITY_MAX_WAIT_SECONDS - 1},
        {"id": "j2", "workflow": "API-U06V9-9图3音", "created_at": now - 10},
    ]
    assert [x["id"] for x in fleet.order_for_node("primary", q_old, now=now)] == ["j1", "j2"]

    # Starvation guard 2: streak >= AFFINITY_MAX_STREAK -> strict FIFO/RR
    fleet.affinity_streak["primary"] = gpu_pool.AFFINITY_MAX_STREAK
    assert [x["id"] for x in fleet.order_for_node("primary", q, now=now)] == ["j1", "j2", "j3"]
