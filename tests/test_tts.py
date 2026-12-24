"""Assert-based tests for extract_emotion_and_clean_text.

Run directly:  python tests/test_tts.py
Or via pytest: python -m pytest tests/test_tts.py -q
"""
import base64
import json
import os
import sys
import tempfile
import types
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import tts as tts_mod
from tts import extract_emotion_and_clean_text


def test_no_emotion_returns_unchanged():
    assert extract_emotion_and_clean_text("今天天气真好") == ("今天天气真好", None)


def test_leading_emotion():
    assert extract_emotion_and_clean_text("[开心] 今天天气真好") == ("今天天气真好", ["用开心的语气说"])


def test_multiple_leading_emotions():
    assert extract_emotion_and_clean_text("[开心][快速] 你好") == ("你好", ["用开心的语气说", "用快速的语气说"])


def test_brackets_in_body_untouched():
    assert extract_emotion_and_clean_text("参考 [1] 和 [2]") == ("参考 [1] 和 [2]", None)
    assert extract_emotion_and_clean_text("详见 [Hermes Agent](https://example.com)") == (
        "详见 [Hermes Agent](https://example.com)", None,
    )
    assert extract_emotion_and_clean_text("配置项是 list[str]，注意类型") == ("配置项是 list[str]，注意类型", None)
    assert extract_emotion_and_clean_text("他说：“[笑]”，然后走了") == ("他说：“[笑]”，然后走了", None)


def test_emotion_then_body_brackets():
    assert extract_emotion_and_clean_text("[开心] 参考 [1] 和 [2]") == ("参考 [1] 和 [2]", ["用开心的语气说"])


def test_explicit_instruction_not_doubled():
    assert extract_emotion_and_clean_text("[开心的语气] 你好") == ("你好", ["用开心的语气说"])
    assert extract_emotion_and_clean_text("[用开心的语气说] 你好") == ("你好", ["用开心的语气说"])


def test_only_tags_or_blank_tag_unchanged():
    assert extract_emotion_and_clean_text("[开心]") == ("[开心]", None)
    assert extract_emotion_and_clean_text("[ ] 你好") == ("[ ] 你好", None)


def test_leading_whitespace_allowed():
    assert extract_emotion_and_clean_text("  [开心] 你好") == ("你好", ["用开心的语气说"])


class _FakeResponse:
    def __init__(self, lines):
        self._lines = lines

    def raise_for_status(self):
        pass

    def iter_lines(self, decode_unicode=True):
        return iter(self._lines)


def _run_tts_with_fake_http(text, voice=None, cfg=None):
    """Call _volcengine_tts with a stub ``requests`` module; return captured call."""
    captured = {}
    lines = [
        json.dumps({"code": 0, "data": base64.b64encode(b"MP3DATA").decode()}),
        json.dumps({"code": 20000000, "message": "OK", "data": None}),
    ]
    fake_requests = types.ModuleType("requests")

    def post(url, json=None, headers=None, stream=True, timeout=60):
        captured.update(url=url, payload=json, headers=headers)
        return _FakeResponse(lines)

    fake_requests.post = post
    missing = object()
    saved_requests = sys.modules.get("requests", missing)
    sys.modules["requests"] = fake_requests
    try:
        with patch.object(tts_mod, "get_secret", return_value="test-key"), \
                tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "out.mp3")
            tts_mod._volcengine_tts(text, out, cfg if cfg is not None else {}, voice=voice)
            with open(out, "rb") as f:
                captured["audio"] = f.read()
    finally:
        if saved_requests is missing:
            sys.modules.pop("requests", None)
        else:
            sys.modules["requests"] = saved_requests
    return captured


def test_clone_voice_not_preset_and_resource_resolution():
    assert not any(v.startswith("S_") for v in tts_mod.VOICES.values())
    assert tts_mod.resolve_resource_id("S_us0rwyn72") == "seed-icl-2.0"
    assert tts_mod.resolve_resource_id("S_anyclonedvoice") == "seed-icl-2.0"
    assert tts_mod.resolve_resource_id("S_us0rwyn72", {"resource_id": "seed-icl-1.0"}) == "seed-icl-1.0"
    assert tts_mod.resolve_resource_id("zh_female_vv_uranus_bigtts") == "seed-tts-2.0"
    assert tts_mod.resolve_resource_id("zh_male_M392_conversation_wvae_bigtts") == "seed-tts-1.0"
    assert tts_mod.resolve_resource_id("zh_male_unknown_voice") == "seed-tts-2.0"


def test_clone_voice_comes_from_config_in_clone_mode():
    cfg = {"volcengine": {
        "voice_mode": "clone",
        "speaker": "zh_female_gentle",
        "clone_voice_id": "S_anyclonedvoice1",
        "clone_voice_name": "我的复刻音色",
    }}
    assert tts_mod.configured_clone_voice(cfg["volcengine"]) == ("S_anyclonedvoice1", "我的复刻音色")
    captured = _run_tts_with_fake_http("[开心] 你好", cfg=cfg)
    assert captured["headers"]["X-Api-Resource-Id"] == "seed-icl-2.0"
    rp = captured["payload"]["req_params"]
    assert rp["speaker"] == "S_anyclonedvoice1"
    assert rp["model"] == "seed-tts-2.0-standard"
    assert rp["text"] == "你好"
    assert "additions" not in rp
    assert captured["audio"] == b"MP3DATA"


def test_voice_mode_switches_between_preset_and_clone():
    cfg = {"volcengine": {
        "speaker": "zh_female_gentle",
        "clone_voice_id": "S_anyclonedvoice1",
        "clone_voice_name": "我的复刻音色",
    }}
    # 默认 preset：使用语音合成音色，忽略 clone_voice_id
    assert tts_mod.resolve_voice_mode(cfg["volcengine"]) == "preset"
    captured = _run_tts_with_fake_http("你好", cfg=cfg)
    assert captured["headers"]["X-Api-Resource-Id"] == "seed-tts-2.0"
    assert captured["payload"]["req_params"]["speaker"] == "zh_female_vv_uranus_bigtts"
    assert "model" not in captured["payload"]["req_params"]

    # clone：使用复刻音色（优先于 speaker）
    cfg["volcengine"]["voice_mode"] = "clone"
    captured = _run_tts_with_fake_http("你好", cfg=cfg)
    assert captured["headers"]["X-Api-Resource-Id"] == "seed-icl-2.0"
    assert captured["payload"]["req_params"]["speaker"] == "S_anyclonedvoice1"
    assert captured["payload"]["req_params"]["model"] == "seed-tts-2.0-standard"

    # 别名与非法值
    assert tts_mod.resolve_voice_mode({"voice_mode": "音色复刻"}) == "clone"
    assert tts_mod.resolve_voice_mode({"voice_mode": "语音合成"}) == "preset"
    assert tts_mod.resolve_voice_mode({"voice_mode": "bogus"}) == "preset"
    assert tts_mod.resolve_voice_mode({}) == "preset"


def test_clone_voice_request_uses_icl_resource_and_model_no_emotion():
    captured = _run_tts_with_fake_http(
        "[开心] 你好", cfg={"volcengine": {"voice_mode": "clone", "clone_voice_id": "S_us0rwyn72"}},
    )
    assert captured["headers"]["X-Api-Resource-Id"] == "seed-icl-2.0"
    rp = captured["payload"]["req_params"]
    assert rp["speaker"] == "S_us0rwyn72"
    assert rp["model"] == "seed-tts-2.0-standard"
    assert rp["text"] == "你好"
    assert "additions" not in rp
    assert captured["audio"] == b"MP3DATA"


def test_clone_voice_raw_id_and_model_override():
    captured = _run_tts_with_fake_http(
        "你好", voice="S_anyclonedvoice",
        cfg={"volcengine": {"model": "seed-tts-2.0-custom"}},
    )
    assert captured["headers"]["X-Api-Resource-Id"] == "seed-icl-2.0"
    rp = captured["payload"]["req_params"]
    assert rp["speaker"] == "S_anyclonedvoice"
    assert rp["model"] == "seed-tts-2.0-custom"
    assert "additions" not in rp


def test_tts20_voice_keeps_context_texts_without_model():
    captured = _run_tts_with_fake_http("[开心] 你好", voice="zh_female_gentle")
    assert captured["headers"]["X-Api-Resource-Id"] == "seed-tts-2.0"
    rp = captured["payload"]["req_params"]
    assert "model" not in rp
    assert json.loads(rp["additions"]) == {"context_texts": ["用开心的语气说"]}


if __name__ == "__main__":
    tests = [
        (name, fn) for name, fn in sorted(globals().items())
        if name.startswith("test_") and isinstance(fn, types.FunctionType)
    ]
    failed = 0
    for name, fn in tests:
        try:
            fn()
            print(f"PASS  {name}")
        except AssertionError as exc:
            failed += 1
            print(f"FAIL  {name}: {exc}")
    print(f"\n{len(tests) - failed}/{len(tests)} passed")
    sys.exit(1 if failed else 0)
