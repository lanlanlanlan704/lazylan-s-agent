# 本地嵌入：用 onnxruntime + tokenizers 跑 bge-small-zh-v1.5。
# 模型文件放在 backend/data/models/bge-small-zh-v1.5/，不进 git。

import threading

import numpy as np

from app.agent import config

MAX_TOKENS = 512


class EmbeddingUnavailable(Exception):
    """模型缺失或加载失败，调用方应回退关键词检索。"""


_lock = threading.Lock()
_session = None
_tokenizer = None


def _load():
    """懒加载 ONNX 会话与分词器；失败抛 EmbeddingUnavailable。"""
    global _session, _tokenizer
    if _session is not None and _tokenizer is not None:
        return _session, _tokenizer

    with _lock:
        if _session is not None and _tokenizer is not None:
            return _session, _tokenizer

        model_dir = config.embedding_model_dir()
        model_path = model_dir / "model_optimized.onnx"
        tokenizer_path = model_dir / "tokenizer.json"
        if not model_path.is_file() or not tokenizer_path.is_file():
            raise EmbeddingUnavailable(f"嵌入模型不完整：{model_dir}")

        try:
            import onnxruntime as ort
            from tokenizers import Tokenizer

            options = ort.SessionOptions()
            options.intra_op_num_threads = config.embedding_threads()
            session = ort.InferenceSession(
                str(model_path),
                sess_options=options,
                providers=["CPUExecutionProvider"],
            )
            tokenizer = Tokenizer.from_file(str(tokenizer_path))
            tokenizer.enable_truncation(max_length=MAX_TOKENS)
        except Exception as exc:  # onnxruntime / tokenizers 的加载异常
            raise EmbeddingUnavailable(str(exc)) from exc

        _session, _tokenizer = session, tokenizer
        return _session, _tokenizer


def is_available() -> bool:
    try:
        _load()
        return True
    except EmbeddingUnavailable:
        return False


def embed(texts: list[str]) -> list[list[float]]:
    """把一批文本转成归一化向量（BGE 用 CLS 池化）。

    按文本长度排序后分批送入 ONNX，减少批内 padding；返回值顺序与输入一致。
    """
    if not texts:
        return []

    session, tokenizer = _load()
    batch_size = max(1, config.knowledge_embed_batch_size())
    order = sorted(range(len(texts)), key=lambda index: len(texts[index] or ""))
    vectors: list[list[float] | None] = [None] * len(texts)

    for start in range(0, len(order), batch_size):
        batch = order[start : start + batch_size]
        batch_vectors = _embed_batch(session, tokenizer, [texts[index] for index in batch])
        for index, vector in zip(batch, batch_vectors):
            vectors[index] = vector
    return vectors  # type: ignore[return-value]


def _embed_batch(session, tokenizer, texts: list[str]) -> list[list[float]]:
    """一个批次内的实际推理；调用方保证 texts 非空。"""
    encodings = [tokenizer.encode(text or "") for text in texts]
    length = max(len(encoding.ids) for encoding in encodings) or 1

    input_ids = np.zeros((len(encodings), length), dtype=np.int64)
    attention_mask = np.zeros((len(encodings), length), dtype=np.int64)
    for row, encoding in enumerate(encodings):
        size = len(encoding.ids)
        input_ids[row, :size] = encoding.ids
        attention_mask[row, :size] = 1
    token_type_ids = np.zeros_like(input_ids)

    feed = {
        "input_ids": input_ids,
        "attention_mask": attention_mask,
        "token_type_ids": token_type_ids,
    }
    outputs = session.run(None, feed)
    hidden = outputs[0]

    vectors = hidden[:, 0, :]  # BGE 使用 [CLS] 位置
    norms = np.linalg.norm(vectors, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    vectors = vectors / norms
    return vectors.astype(np.float32).tolist()
