# 嵌入模型下载：从 ModelScope 拉 bge-small-zh-v1.5 到本地目录。
# 模型约 91 MB，不进 git；首次部署执行一次 `cli download` 即可。

import os
from pathlib import Path

import httpx

from app.agent import config

MODEL_ID = "Qdrant/bge-small-zh-v1.5"
# 建索引和检索只认这两个文件，下载后据此判断是否完整
REQUIRED_FILES = ("model_optimized.onnx", "tokenizer.json")

# rerank 模型不在 ModelScope 上，走 HF 镜像直接下文件
RERANK_REPO = "Xenova/bge-reranker-base"
RERANK_FILES = (
    ("onnx/model_int8.onnx", "onnx/model.onnx"),
    ("tokenizer.json", "tokenizer.json"),
    ("sentencepiece.bpe.model", "sentencepiece.bpe.model"),
    ("config.json", "config.json"),
    ("special_tokens_map.json", "special_tokens_map.json"),
    ("tokenizer_config.json", "tokenizer_config.json"),
)
RERANK_REQUIRED = ("onnx/model.onnx", "tokenizer.json")


class DownloadError(Exception):
    """模型下载失败，调用方负责转成命令行输出。"""


def download_model(dest: Path | None = None) -> dict:
    """把本地嵌入模型下载到 dest（默认 backend/data/models/bge-small-zh-v1.5）。

    什么时候该用我：新机器第一次部署，`rebuild` 报「嵌入模型不可用」时。
    下载完成后执行 `rebuild` 建索引；不下载也不影响对话，检索会自动走关键词。
    """
    target = Path(dest) if dest else config.embedding_model_dir()
    target.mkdir(parents=True, exist_ok=True)

    try:
        from modelscope import snapshot_download
    except ImportError as exc:
        raise DownloadError("缺少 modelscope，先执行 pip install -r requirements.txt") from exc

    try:
        snapshot_download(MODEL_ID, local_dir=str(target))
    except Exception as exc:  # 网络、鉴权、磁盘等异常统一转成可读错误
        raise DownloadError(f"下载失败：{exc}") from exc

    missing = [name for name in REQUIRED_FILES if not (target / name).is_file()]
    if missing:
        raise DownloadError(f"模型文件不完整，缺少：{', '.join(missing)}")

    return {"ok": True, "model": MODEL_ID, "dir": str(target)}


def download_rerank_model(dest: Path | None = None) -> dict:
    """把 rerank 模型下载到 dest（默认 backend/data/models/bge-reranker-base）。

    什么时候该用我：启用 rerank 但 `RERANK_MODEL_DIR` 下没有模型时。
    模型约 300 MB，不进 git；下载失败时检索会保留原顺序，不影响回答。
    """
    target = Path(dest) if dest else config.rerank_model_dir()
    target.mkdir(parents=True, exist_ok=True)
    endpoint = os.getenv("HF_ENDPOINT", "https://hf-mirror.com").rstrip("/")

    try:
        with httpx.Client(follow_redirects=True, timeout=600) as client:
            for remote, local in RERANK_FILES:
                path = target / local
                path.parent.mkdir(parents=True, exist_ok=True)
                with client.stream(
                    "GET",
                    f"{endpoint}/{RERANK_REPO}/resolve/main/{remote}",
                ) as response:
                    response.raise_for_status()
                    with path.open("wb") as handle:
                        for block in response.iter_bytes(1024 * 1024):
                            handle.write(block)
    except Exception as exc:
        raise DownloadError(f"下载失败：{exc}") from exc

    missing = [name for name in RERANK_REQUIRED if not (target / name).is_file()]
    if missing:
        raise DownloadError(f"模型文件不完整，缺少：{', '.join(missing)}")

    return {"ok": True, "model": RERANK_REPO, "dir": str(target)}
