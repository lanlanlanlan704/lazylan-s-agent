# 模型下载测试：不联网，用替身验证目录、完整性检查与 CLI 输出。

import sys
import types
from pathlib import Path

import pytest

from app.agent.knowledge import cli, downloader


def _install_fake_modelscope(monkeypatch, snapshot_download):
    """把假的 modelscope 模块塞进 sys.modules，供延迟导入使用。"""
    module = types.ModuleType("modelscope")
    module.snapshot_download = snapshot_download
    monkeypatch.setitem(sys.modules, "modelscope", module)


def test_download_model_writes_required_files(monkeypatch, tmp_path):
    calls = {}

    def fake_snapshot_download(model_id, local_dir):
        calls["model_id"] = model_id
        calls["local_dir"] = local_dir
        target = Path(local_dir)
        (target / "model_optimized.onnx").write_bytes(b"fake-onnx")
        (target / "tokenizer.json").write_text("{}", encoding="utf-8")

    _install_fake_modelscope(monkeypatch, fake_snapshot_download)

    result = downloader.download_model(tmp_path / "model")

    assert result == {
        "ok": True,
        "model": downloader.MODEL_ID,
        "dir": str(tmp_path / "model"),
    }
    assert calls["model_id"] == downloader.MODEL_ID
    assert calls["local_dir"] == str(tmp_path / "model")


def test_download_model_rejects_incomplete_files(monkeypatch, tmp_path):
    def fake_snapshot_download(model_id, local_dir):
        (Path(local_dir) / "tokenizer.json").write_text("{}", encoding="utf-8")

    _install_fake_modelscope(monkeypatch, fake_snapshot_download)

    with pytest.raises(downloader.DownloadError, match="model_optimized.onnx"):
        downloader.download_model(tmp_path / "model")


def test_download_model_without_modelscope(monkeypatch, tmp_path):
    # None 会让 `from modelscope import ...` 抛 ImportError
    monkeypatch.setitem(sys.modules, "modelscope", None)

    with pytest.raises(downloader.DownloadError, match="modelscope"):
        downloader.download_model(tmp_path / "model")


def test_cli_download_success(monkeypatch, capsys):
    monkeypatch.setattr(
        downloader, "download_model", lambda: {"ok": True, "model": downloader.MODEL_ID}
    )

    assert cli.main(["download"]) == 0
    assert '"ok": true' in capsys.readouterr().out


def test_cli_download_failure(monkeypatch, capsys):
    def broken():
        raise downloader.DownloadError("模型文件不完整")

    monkeypatch.setattr(downloader, "download_model", broken)

    assert cli.main(["download"]) == 1
    output = capsys.readouterr().out
    assert '"ok": false' in output
    assert "模型文件不完整" in output
