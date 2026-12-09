# rerank：用交叉编码模型给「问题 + 候选文档」逐对打分，重新排序。
# 模型放在 backend/data/models/bge-reranker-base/，不进 git。

import threading

import numpy as np

from app.agent import config

MODEL_FILE = ("onnx", "model.onnx")
TOKENIZER_FILE = "tokenizer.json"

_lock = threading.Lock()
_session = None
_tokenizer = None
_input_names: set[str] = set()
_available: bool | None = None


class RerankUnavailable(Exception):
    """模型缺失或加载失败，调用方应保留原顺序。"""


def _load():
    global _session, _tokenizer, _input_names
    if _session is not None and _tokenizer is not None:
        return _session, _tokenizer

    with _lock:
        if _session is not None and _tokenizer is not None:
            return _session, _tokenizer

        model_dir = config.rerank_model_dir()
        model_path = model_dir.joinpath(*MODEL_FILE)
        tokenizer_path = model_dir / TOKENIZER_FILE
        if not model_path.is_file() or not tokenizer_path.is_file():
            raise RerankUnavailable(f"rerank 模型不完整：{model_dir}")

        try:
            import onnxruntime as ort
            from tokenizers import Tokenizer

            options = ort.SessionOptions()
            options.intra_op_num_threads = config.rerank_threads()
            session = ort.InferenceSession(
                str(model_path),
                sess_options=options,
                providers=["CPUExecutionProvider"],
            )
            tokenizer = Tokenizer.from_file(str(tokenizer_path))
            tokenizer.enable_truncation(max_length=config.rerank_max_length())
        except Exception as exc:
            raise RerankUnavailable(str(exc)) from exc

        _input_names = {item.name for item in session.get_inputs()}
        _session, _tokenizer = session, tokenizer
        return _session, _tokenizer


def is_available() -> bool:
    global _available
    if _available is None:
        try:
            _load()
            _available = True
        except RerankUnavailable:
            _available = False
    return _available


def enabled() -> bool:
    """开关打开且模型可用。"""
    return config.rerank_enabled() and is_available()


def score_pairs(query: str, texts: list[str]) -> list[float]:
    """给每个「问题 + 文档」对打分，返回 0～1 的相关性分数。"""
    if not texts:
        return []

    session, tokenizer = _load()
    encodings = [tokenizer.encode(query or "", text or "") for text in texts]
    length = max(len(encoding.ids) for encoding in encodings) or 1

    input_ids = np.zeros((len(encodings), length), dtype=np.int64)
    attention_mask = np.zeros((len(encodings), length), dtype=np.int64)
    for row, encoding in enumerate(encodings):
        size = len(encoding.ids)
        input_ids[row, :size] = encoding.ids
        attention_mask[row, :size] = 1

    feed = {"input_ids": input_ids, "attention_mask": attention_mask}
    if "token_type_ids" in _input_names:
        feed["token_type_ids"] = np.zeros_like(input_ids)

    outputs = session.run(None, feed)
    logits = np.asarray(outputs[0]).reshape(len(encodings), -1)[:, 0]
    scores = 1.0 / (1.0 + np.exp(-logits))
    return [float(score) for score in scores]
