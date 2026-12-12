"""Unit tests for Method 1 ComfyUI workflow zero-loss patcher."""

from __future__ import annotations

import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import patch_comfy_method1 as m1


def _sample_u00_graph() -> dict:
    return {
        "106": {
            "class_type": "SamplerCustomAdvanced",
            "inputs": {"noise": ["319", 5], "guider": ["320", 0], "latent_image": ["321", 0]},
        },
        "109": {"class_type": "VAEDecode", "inputs": {"samples": ["313", 0], "vae": ["319", 1]}},
        "110": {"class_type": "VAEDecodeAudio", "inputs": {"samples": ["313", 0], "vae": ["319", 2]}},
        "143": {
            "class_type": "MiniMaxChunkFeedForward",
            "inputs": {"chunks": 2, "seq_threshold": 4096, "model": ["319", 3]},
        },
        "208": {
            "class_type": "ModelPreviewOverrideKJ",
            "inputs": {"tiny_vae": "taeh3.safetensors", "model": ["143", 0], "vae": ["319", 1]},
        },
        "303": {"class_type": "MiniMaxH3ReferenceToVideo", "inputs": {"clip": ["319", 0]}},
        "313": {
            "class_type": "VRAMCleanup",
            "inputs": {"offload_model": True, "offload_cache": True, "anything": ["106", 1]},
        },
        "319": {"class_type": "ZealmanSealedBlock", "inputs": {"payload": "opaque"}},
        "320": {"class_type": "ZealmanSealedBlock", "inputs": {"in_0": ["303", 0], "in_1": ["208", 0]}},
        "_api_config": {
            "customLabels": {
                "143:chunks": "chunks",
                "208:preview_fps": "fps",
                "313:offload_model": "off",
                "313:offload_cache": "cache",
                "303:prompt": "p",
            },
            "enabledParams": {
                "143:chunks": False,
                "208:preview_fps": False,
                "313:offload_model": False,
                "313:offload_cache": False,
                "303:prompt": True,
            },
            "formValues": {"143:chunks": 2, "313:offload_cache": True, "303:prompt": "hello"},
            "apiNames": {"143:chunks": "chunks", "303:prompt": "prompt"},
        },
    }


def test_default_preserve_cache_mode():
    wf = _sample_u00_graph()
    patched, diff = m1.patch_workflow_method1(wf)

    assert diff["changed"] is True
    assert diff["vram_cleanup_mode"] == "preserve_cache"
    assert {n["node_id"] for n in diff["removed_nodes"]} == {"143", "208"}
    assert "143" not in patched and "208" not in patched
    # Chained MiniMaxChunkFeedForward(143) -> ModelPreviewOverrideKJ(208) -> SealedBlock(320)
    assert patched["320"]["inputs"]["in_1"] == ["319", 3]

    # VRAMCleanup kept with offload_model=True and offload_cache=False
    assert "313" in patched
    assert patched["313"]["inputs"]["offload_model"] is True
    assert patched["313"]["inputs"]["offload_cache"] is False
    assert patched["_api_config"]["formValues"]["313:offload_cache"] is False
    assert len(diff["modified_nodes"]) == 1
    assert diff["modified_nodes"][0]["node_id"] == "313"

    # Disabled keys for removed nodes pruned; enabled user param preserved
    cfg = patched["_api_config"]
    assert "143:chunks" not in cfg["customLabels"]
    assert "208:preview_fps" not in cfg["enabledParams"]
    assert cfg["enabledParams"]["303:prompt"] is True

    # Idempotency
    patched2, diff2 = m1.patch_workflow_method1(patched)
    assert diff2["changed"] is False
    assert patched2 == patched


def test_remove_vram_cleanup_mode():
    wf = _sample_u00_graph()
    patched, diff = m1.patch_workflow_method1(wf, vram_cleanup_mode="remove")

    assert {n["node_id"] for n in diff["removed_nodes"]} == {"143", "208", "313"}
    assert "313" not in patched
    assert patched["109"]["inputs"]["samples"] == ["106", 1]
    assert patched["110"]["inputs"]["samples"] == ["106", 1]
    assert "313:offload_model" not in patched["_api_config"]["customLabels"]


def test_u03_ram_cleanup_removed_and_vram_cache_preserved():
    wf = {
        "134": {"class_type": "SamplerCustomAdvanced", "inputs": {}},
        "147": {
            "class_type": "VRAMCleanup",
            "inputs": {"offload_model": True, "offload_cache": True, "anything": ["134", 0]},
        },
        "131": {"class_type": "VAEDecode", "inputs": {"samples": ["147", 0]}},
        "138": {"class_type": "CreateVideo", "inputs": {"images": ["131", 0]}},
        "122": {"class_type": "RAMCleanup", "inputs": {"clean_file_cache": True, "anything": ["138", 0]}},
        "92": {"class_type": "SaveVideo", "inputs": {"video": ["122", 0]}},
    }
    patched, diff = m1.patch_workflow_method1(wf)
    assert {n["node_id"] for n in diff["removed_nodes"]} == {"122"}
    assert patched["92"]["inputs"]["video"] == ["138", 0]
    assert patched["147"]["inputs"]["offload_model"] is True
    assert patched["147"]["inputs"]["offload_cache"] is False


def test_refuses_to_remove_node_with_enabled_api_param():
    wf = _sample_u00_graph()
    wf["_api_config"]["enabledParams"]["143:chunks"] = True
    patched, diff = m1.patch_workflow_method1(wf)
    assert "143" in patched
    assert "208" not in patched
    assert patched["320"]["inputs"]["in_1"] == ["143", 0]
    assert any(s["node_id"] == "143" for s in diff["skipped_nodes"])


def test_cli_in_place_and_rollback(tmp_path: pathlib.Path):
    wf_file = tmp_path / "API-U00.json"
    orig = _sample_u00_graph()
    wf_file.write_text(json.dumps(orig), encoding="utf-8")

    assert m1.main([str(wf_file), "--in-place", "--backup-suffix", ".bak.v1.1"]) == 0
    bak_file = tmp_path / "API-U00.json.bak.v1.1"
    assert bak_file.exists()
    patched_disk = json.loads(wf_file.read_text(encoding="utf-8"))
    assert "208" not in patched_disk
    assert patched_disk["313"]["inputs"]["offload_cache"] is False

    assert m1.main([str(wf_file), "--rollback", "--backup-suffix", ".bak.v1.1"]) == 0
    assert json.loads(wf_file.read_text(encoding="utf-8")) == orig
