# 语音转写通道：mock（固定文本）与 funasr（本地 Paraformer，经 sherpa-onnx）。
# 模型懒加载，首次转写时初始化；推理串行，避免多人同时录音把 CPU 打满。

import io
import logging
import threading

import numpy as np

from app.agent import config

logger = logging.getLogger(__name__)

SAMPLE_RATE = 16000
# mock 通道返回的固定文本：测试和无模型演示用
MOCK_TEXT = "帮我查一下周三的课表"

_recognizer = None
_model_lock = threading.Lock()
# sherpa-onnx 的 recognizer 不保证并发安全，串行推理最稳
_infer_lock = threading.Lock()


class VoiceProviderError(Exception):
    """转写通道内部错误，由 service 统一翻译成 4001。"""


def mock_transcribe(audio: bytes) -> dict:
    """测试 / 无模型演示：不真正识别，返回固定文本。"""
    return {"text": MOCK_TEXT, "duration": 0.0, "provider": "mock"}


def decode_audio(audio: bytes) -> np.ndarray:
    """把 webm / ogg / wav / mp4 等音频解码成 16 kHz 单声道 float32。

    浏览器 MediaRecorder 在 Chrome/Edge 输出 webm/opus，Safari 输出 mp4/aac，
    统一用 PyAV 解码后重采样，避免后端依赖外部 ffmpeg 命令。
    """
    try:
        import av
    except ImportError as exc:
        raise VoiceProviderError("缺少 av 依赖，无法解码音频") from exc

    try:
        with av.open(io.BytesIO(audio)) as container:
            if not container.streams.audio:
                raise VoiceProviderError("音频里没有可用的声音轨道")
            stream = container.streams.audio[0]
            resampler = av.AudioResampler(format="flt", layout="mono", rate=SAMPLE_RATE)
            chunks = []
            for frame in container.decode(stream):
                for resampled in resampler.resample(frame):
                    chunks.append(resampled.to_ndarray().reshape(-1))
            # 冲刷重采样器缓冲，最后几帧不能丢
            for resampled in resampler.resample(None):
                chunks.append(resampled.to_ndarray().reshape(-1))
    except VoiceProviderError:
        raise
    except Exception as exc:
        raise VoiceProviderError("音频无法解析，可能已损坏或格式不支持") from exc

    if not chunks:
        raise VoiceProviderError("音频为空，没有识别到声音")
    return np.concatenate(chunks).astype(np.float32)


def _load_recognizer():
    """懒加载 Paraformer 模型；只加载一次，失败时抛出可读的错误。"""
    global _recognizer
    if _recognizer is not None:
        return _recognizer

    with _model_lock:
        if _recognizer is not None:
            return _recognizer

        try:
            import sherpa_onnx
        except ImportError as exc:
            raise VoiceProviderError("缺少 sherpa-onnx 依赖，请先安装") from exc

        model_dir = config.asr_model_dir()
        model_path = model_dir / "model.int8.onnx"
        if not model_path.exists():
            model_path = model_dir / "model.onnx"
        tokens = model_dir / "tokens.txt"
        if not model_path.exists() or not tokens.exists():
            raise VoiceProviderError(
                f"语音模型未安装：{model_dir}（需要 model.int8.onnx 和 tokens.txt）"
            )

        logger.info("loading ASR model: %s", model_path)
        _recognizer = sherpa_onnx.OfflineRecognizer.from_paraformer(
            paraformer=str(model_path),
            tokens=str(tokens),
            num_threads=2,
            sample_rate=SAMPLE_RATE,
            feature_dim=80,
            decoding_method="greedy_search",
            debug=False,
        )
    return _recognizer


def funasr_transcribe(audio: bytes) -> dict:
    """本地 Paraformer 转写：整段解码，返回文本与音频时长。"""
    samples = decode_audio(audio)
    duration = len(samples) / SAMPLE_RATE
    recognizer = _load_recognizer()

    with _infer_lock:
        stream = recognizer.create_stream()
        stream.accept_waveform(SAMPLE_RATE, samples)
        recognizer.decode_stream(stream)
        text = (stream.result.text or "").strip()

    return {"text": text, "duration": round(duration, 2), "provider": "funasr"}
