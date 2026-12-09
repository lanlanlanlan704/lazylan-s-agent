# ppt-master 接入层的测试：不真的执行 cli.py，用替身验证命令拼装、白名单与沙箱。

import os
import subprocess
from pathlib import Path

import pytest

from app.agent.documents import pptx_skill, registry, store

USER = "u1"


@pytest.fixture(autouse=True)
def user_context():
    registry.set_current_user(USER)


@pytest.fixture(autouse=True)
def stub_python(monkeypatch):
    """测试不依赖机器上装没装依赖，只验证命令怎么拼。"""
    monkeypatch.setenv("PPTX_SKILL_PYTHON", os.path.abspath("python"))


def _fake_run(argv=None, code=0, stdout="", stderr="", captured=None):
    def fake(args, **kwargs):
        if captured is not None:
            captured["argv"] = args
            captured["cwd"] = kwargs.get("cwd")
        return subprocess.CompletedProcess(args, code, stdout=stdout, stderr=stderr)

    return fake


def test_run_builds_command_and_returns_output(monkeypatch):
    captured = {}
    monkeypatch.setattr(pptx_skill.subprocess, "run", _fake_run(stdout="ok!", captured=captured))

    result = registry.execute("pptx_skill_run", {"command": "config", "args": []})

    assert result["ok"] is True
    assert result["stdout"] == "ok!"
    # 命令形如 [解释器, <仓库>/cli.py, config]
    assert captured["argv"][0] == os.path.abspath("python")
    assert captured["argv"][1].endswith("cli.py")
    assert captured["argv"][2:] == ["config"]
    assert "pptx" in str(captured["cwd"])


def test_run_rejects_command_outside_whitelist(monkeypatch):
    monkeypatch.setattr(pptx_skill.subprocess, "run", _fake_run())

    result = registry.execute("pptx_skill_run", {"command": "update-repo"})

    assert result["ok"] is False
    assert "不允许" in result["error"]


def test_run_rejects_path_escape(monkeypatch):
    monkeypatch.setattr(pptx_skill.subprocess, "run", _fake_run())

    up = registry.execute("pptx_skill_run", {"command": "project", "args": ["init", "../../etc"]})
    absolute = registry.execute("pptx_skill_run", {"command": "project", "args": ["/etc/passwd"]})
    windows_absolute = registry.execute(
        "pptx_skill_run", {"command": "project", "args": [r"C:\Windows\System32"]}
    )

    assert up["ok"] is False
    assert absolute["ok"] is False
    assert windows_absolute["ok"] is False


def test_run_reports_missing_binary(monkeypatch):
    def boom(*args, **kwargs):
        raise FileNotFoundError("python")

    monkeypatch.setattr(pptx_skill.subprocess, "run", boom)

    result = registry.execute("pptx_skill_run", {"command": "config"})

    assert result["ok"] is False
    assert "解释器" in result["error"]


def test_run_reports_timeout(monkeypatch):
    def boom(*args, **kwargs):
        raise subprocess.TimeoutExpired("python", 1)

    monkeypatch.setattr(pptx_skill.subprocess, "run", boom)

    result = registry.execute("pptx_skill_run", {"command": "svg-to-pptx"})

    assert result["ok"] is False
    assert "超时" in result["error"]


def test_run_disabled_by_config(monkeypatch):
    monkeypatch.setenv("PPTX_SKILL_ENABLED", "0")

    result = registry.execute("pptx_skill_run", {"command": "config"})

    assert result["ok"] is False


def test_run_truncates_long_output(monkeypatch):
    monkeypatch.setattr(
        pptx_skill.subprocess, "run", _fake_run(stdout="x" * (pptx_skill.MAX_OUTPUT_CHARS + 100))
    )

    result = registry.execute("pptx_skill_run", {"command": "config"})

    assert "已截断" in result["stdout"]


def test_write_file_lands_in_sandbox():
    result = registry.execute(
        "pptx_write_file", {"filename": "deck/slides/P01.svg", "content": "<svg/>"}
    )

    assert result["ok"] is True
    target = pptx_skill.sandbox_dir(USER) / "deck" / "slides" / "P01.svg"
    assert target.read_text(encoding="utf-8") == "<svg/>"


def test_write_file_rejects_bad_suffix_and_escape():
    bad_suffix = registry.execute("pptx_write_file", {"filename": "a.exe", "content": "x"})
    escape = registry.execute("pptx_write_file", {"filename": "../evil.svg", "content": "x"})

    assert bad_suffix["ok"] is False
    assert escape["ok"] is False


def test_export_registers_file_for_download():
    deck = pptx_skill.sandbox_dir(USER) / "deck"
    deck.mkdir(parents=True, exist_ok=True)
    (deck / "out.pptx").write_bytes(b"PK\x03\x04fake")

    result = pptx_skill.export("deck/out.pptx")

    row = store.get_owned(result["file_id"], USER)
    assert row is not None
    assert row["source"] == "generated"
    assert row["ext"] == "pptx"


def test_export_rejects_missing_file():
    with pytest.raises(Exception) as excinfo:
        pptx_skill.export("deck/none.pptx")

    assert "不存在" in str(excinfo.value)


def test_read_doc_reads_skill_markdown(monkeypatch, tmp_path):
    skill = tmp_path / "skill"
    (skill / "workflows").mkdir(parents=True)
    (skill / "SKILL.md").write_text("# PPT Master Skill\n流程说明", encoding="utf-8")
    (skill / "workflows" / "generate-pptx.md").write_text("生成流程", encoding="utf-8")
    monkeypatch.setenv("PPTX_SKILL_DIR", str(skill))

    ok = registry.execute("pptx_skill_doc", {"name": "workflows/generate-pptx.md"})
    escape = registry.execute("pptx_skill_doc", {"name": "../../backend/app/main.py"})

    assert ok["ok"] is True
    assert ok["content"] == "生成流程"
    assert escape["ok"] is False


def test_render_converts_and_exports(monkeypatch):
    root = pptx_skill.sandbox_dir(USER) / "deck"
    root.mkdir(parents=True, exist_ok=True)
    (root / "P01.svg").write_text("<svg/>", encoding="utf-8")

    def fake_run(command, args=None):
        if command == "svg-to-pptx":
            project, _, name, _ = args  # [目录, "-o", 文件名, "--quick-generate"]
            (pptx_skill.sandbox_dir(USER) / project / name).write_bytes(b"PK\x03\x04deck")
        return {"ok": True, "stdout": "converted", "stderr": "", "exit_code": 0, "outputs": []}

    monkeypatch.setattr(pptx_skill, "run", fake_run)

    result = registry.execute("pptx_render", {"directory": "deck", "output": "demo"})

    assert result["ok"] is True
    assert store.get_owned(result["file_id"], USER)["original_name"] == "demo.pptx"


def test_render_accepts_svg_output_directory_without_nesting(monkeypatch):
    root = pptx_skill.sandbox_dir(USER) / "svg_output"
    root.mkdir(parents=True, exist_ok=True)
    (root / "P01.svg").write_text("<svg/>", encoding="utf-8")
    captured = []

    def fake_run(command, args=None):
        captured.append((command, args))
        if command == "svg-to-pptx":
            project, _, name, _ = args
            (pptx_skill.sandbox_dir(USER) / project / name).write_bytes(b"PK\x03\x04deck")
        return {"ok": True, "stdout": "converted", "stderr": "", "exit_code": 0, "outputs": []}

    monkeypatch.setattr(pptx_skill, "run", fake_run)

    result = registry.execute("pptx_render", {"directory": "svg_output", "output": "demo.pptx"})

    assert result["ok"] is True
    assert not (root / "svg_output").exists()
    assert captured[0][1][0] == "."


def test_render_reports_conversion_failure(monkeypatch):
    root = pptx_skill.sandbox_dir(USER) / "deck"
    root.mkdir(parents=True, exist_ok=True)
    (root / "P01.svg").write_text("<svg/>", encoding="utf-8")

    def fake_run(command, args=None):
        ok = command != "svg-to-pptx"  # 质检通过，转换失败
        return {"ok": ok, "stdout": "", "stderr": "bad svg", "exit_code": 0 if ok else 1, "outputs": []}

    monkeypatch.setattr(pptx_skill, "run", fake_run)

    result = registry.execute("pptx_render", {"directory": "deck"})

    assert result["ok"] is False
    assert "转换失败" in result["error"]


def test_empty_name_lists_available_docs(monkeypatch, tmp_path):
    skill = tmp_path / "skill"
    (skill / "scripts" / "docs").mkdir(parents=True)
    (skill / "scripts" / "docs" / "svg-contract.md").write_text("规范", encoding="utf-8")
    monkeypatch.setenv("PPTX_SKILL_DIR", str(skill))

    result = registry.execute("pptx_skill_doc", {"name": ""})

    assert result["ok"] is True
    assert "scripts/docs/svg-contract.md" in result["docs"]


# ---------------------------------------------------------------- 改已有 PPT


def _fake_import_run(captured=None):
    """模拟 pptx-to-svg --roundtrip：写出工作区目录后返回成功。"""

    def fake(args, **kwargs):
        work = Path(kwargs["cwd"])
        if captured is not None:
            captured["argv"] = args
        workspace = args[args.index("-o") + 1]
        flat = work / workspace / "authoring-svg-flat"
        flat.mkdir(parents=True, exist_ok=True)
        (flat / "slide_01.svg").write_text("<svg id='p1'/>", encoding="utf-8")
        (flat / "authoring_summary.json").write_text(
            '{"pages": [{"slide": 1}]}', encoding="utf-8"
        )
        return subprocess.CompletedProcess(args, 0, stdout="imported", stderr="")

    return fake


def test_edit_open_builds_roundtrip_workspace(monkeypatch, tmp_path):
    captured = {}
    monkeypatch.setattr(pptx_skill.subprocess, "run", _fake_import_run(captured))
    source = tmp_path / "原稿.pptx"
    source.write_bytes(b"PK\x03\x04fake")

    result = pptx_skill.edit_open(USER, source, "原稿.pptx")

    assert "pptx-to-svg" in captured["argv"]
    assert "--roundtrip" in captured["argv"]
    assert result["workspace"].startswith("projects/")
    assert "pages" in result["roster"]


def test_edit_open_reports_import_failure(monkeypatch, tmp_path):
    monkeypatch.setattr(
        pptx_skill.subprocess,
        "run",
        lambda args, **kwargs: subprocess.CompletedProcess(args, 1, stdout="", stderr="坏了"),
    )
    source = tmp_path / "a.pptx"
    source.write_bytes(b"PK")

    with pytest.raises(Exception) as excinfo:
        pptx_skill.edit_open(USER, source, "a.pptx")

    assert "导入" in str(excinfo.value)


def test_edit_write_then_read_page(monkeypatch, tmp_path):
    monkeypatch.setattr(pptx_skill.subprocess, "run", _fake_import_run())
    source = tmp_path / "a.pptx"
    source.write_bytes(b"PK")
    workspace = pptx_skill.edit_open(USER, source, "a.pptx")["workspace"]

    written = registry.execute(
        "pptx_edit_write_page",
        {"workspace": workspace, "page": "slide_01", "content": "<svg id='new'/>"},
    )
    read = registry.execute(
        "pptx_edit_read_page", {"workspace": workspace, "page": "slide_01.svg"}
    )

    assert written["ok"] is True
    assert read["content"] == "<svg id='new'/>"
    assert read["truncated"] is False


def test_edit_read_page_rejects_missing_page(monkeypatch, tmp_path):
    monkeypatch.setattr(pptx_skill.subprocess, "run", _fake_import_run())
    source = tmp_path / "a.pptx"
    source.write_bytes(b"PK")
    workspace = pptx_skill.edit_open(USER, source, "a.pptx")["workspace"]

    result = registry.execute(
        "pptx_edit_read_page", {"workspace": workspace, "page": "slide_99"}
    )

    assert result["ok"] is False
    assert "不存在" in result["error"]


def test_edit_check_runs_both_commands(monkeypatch):
    calls = []

    def fake(args, **kwargs):
        calls.append(args[2])
        code = 1 if args[2] == "svg-quality-check" else 0
        return subprocess.CompletedProcess(args, code, stdout="bad", stderr="")

    monkeypatch.setattr(pptx_skill.subprocess, "run", fake)

    result = registry.execute("pptx_edit_check", {"workspace": "projects/x"})

    assert calls == ["svg-authoring-view", "svg-quality-check"]
    assert result["ok"] is False


def test_edit_export_registers_file(monkeypatch):
    def fake(args, **kwargs):
        if args[2] == "svg-to-pptx":
            exports = Path(kwargs["cwd"]) / "projects" / "p1" / "exports"
            exports.mkdir(parents=True, exist_ok=True)
            (exports / "deck.pptx").write_bytes(b"PK\x03\x04new")
        return subprocess.CompletedProcess(
            args, 0, stdout="Round-trip export summary: passthrough=2 rebuilt=1", stderr=""
        )

    monkeypatch.setattr(pptx_skill.subprocess, "run", fake)

    result = registry.execute("pptx_edit_export", {"workspace": "projects/p1"})

    assert result["ok"] is True
    row = store.get_owned(result["file_id"], USER)
    assert row["ext"] == "pptx"
    assert "passthrough=2" in result["receipt"]


def test_edit_mode_exposes_ppt_edit_tools():
    from app.agent.documents import service

    names = service._edit_tool_names()

    assert "pptx_edit_open" in names
    assert "pptx_edit_read_page" in names
    assert "pptx_skill_doc" in names  # 改 PPT 前要读 workflows 规范
    assert "docx_create" not in names  # 生成类仍然挡住


# ---------------------------------------------------------------- 本地执行拼装


def test_local_runner_uses_repo_cli(monkeypatch):
    """直接跑仓库里的 cli.py，版本与仓库一致。"""
    monkeypatch.setattr(pptx_skill, "pptx_skill_dir", lambda: Path("/skill/dir"))
    monkeypatch.setattr(Path, "is_file", lambda self: True)
    captured = {}
    monkeypatch.setattr(pptx_skill.subprocess, "run", _fake_run(stdout="ok", captured=captured))

    result = registry.execute("pptx_skill_run", {"command": "config", "args": []})

    assert result["ok"] is True
    assert captured["argv"][1] == str(Path("/skill/dir") / "cli.py")
    assert captured["argv"][2:] == ["config"]


def test_local_runner_reports_missing_entry(monkeypatch):
    monkeypatch.setattr(pptx_skill, "pptx_skill_dir", lambda: Path("/nope"))
    monkeypatch.setattr(Path, "is_file", lambda self: False)

    result = registry.execute("pptx_skill_run", {"command": "config"})

    assert result["ok"] is False
    assert "入口" in result["error"]


def test_local_runner_respects_python_setting(monkeypatch):
    fake_python = os.path.abspath(os.path.join("pybin", "python"))
    monkeypatch.setenv("PPTX_SKILL_PYTHON", fake_python)
    monkeypatch.setattr(pptx_skill, "pptx_skill_dir", lambda: Path("/skill"))
    monkeypatch.setattr(Path, "is_file", lambda self: True)
    captured = {}
    monkeypatch.setattr(pptx_skill.subprocess, "run", _fake_run(stdout="", captured=captured))

    registry.execute("pptx_skill_run", {"command": "config"})

    assert captured["argv"][0] == fake_python
