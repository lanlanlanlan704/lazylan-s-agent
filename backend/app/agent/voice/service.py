# 语音输入能力层：开关、大小、格式、时长校验与 provider 编排。
# 不依赖 Web 框架，参数和返回值都是可 JSON 序列化的普通类型。

from pathlib import Path

from app.agent import config
from app.agent.voice import providers

# 允许的音频扩展名；浏览器录音主要是 webm（Chrome/Edge）和 mp4（Safari）
ALLOWED_EXTS = {"webm", "ogg", "wav", "mp3", "m4a", "mp4", "aac", "opus"}


class VoiceError(Exception):
    """语音输入相关的业务错误，由路由层统一翻译成 {code, message}。"""

    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def _extension(filename: str) -> str:
    name = (filename or "").strip()
    return Path(name).suffix.lstrip(".").lower() if "." in name else ""


def transcribe(audio: bytes, filename: str = "") -> dict:
    """把一段录音转成文字，返回文本、语言、时长和使用的通道。

    用户在 AI 助手里点麦克风说话时使用；结果只填输入框，不自动发送。
    语音输入未开启、录音为空、格式不支持、超过大小或时长、模型缺失或推理失败时抛 VoiceError。
    """
    if not config.asr_enabled():
        raise VoiceError(1001, "语音输入未开启")

    if not audio:
        raise VoiceError(1001, "录音为空，请重新录制")

    max_mb = config.asr_max_mb()
    if len(audio) > max_mb * 1024 * 1024:
        raise VoiceError(1005, f"录音不能超过 {max_mb}MB")

    ext = _extension(filename)
    if ext and ext not in ALLOWED_EXTS:
        raise VoiceError(1005, "只支持 webm / ogg / wav / mp3 / m4a / mp4 格式")

    provider = config.asr_provider()
    try:
        if provider == "mock":
            result = providers.mock_transcribe(audio)
        elif provider == "funasr":
            result = providers.funasr_transcribe(audio)
        else:
            raise providers.VoiceProviderError(f"未知的转写通道：{provider}")
    except providers.VoiceProviderError as exc:
        raise VoiceError(4001, str(exc))

    duration = float(result.get("duration") or 0)
    if duration > config.asr_max_seconds():
        raise VoiceError(1001, f"录音不能超过 {config.asr_max_seconds()} 秒")

    text = (result.get("text") or "").strip()
    if not text:
        raise VoiceError(4001, "没有识别到内容，请再说一次")

    return {
        "text": text,
        "language": config.asr_language(),
        "duration": round(duration, 2),
        "provider": provider,
    }
