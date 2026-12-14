# 把 ppt-master 的 CLI 包装成后端可调用的能力。
# 模型只能通过白名单命令操作、只能在自己用户目录下的沙箱里读写，
# 产出的 .pptx 经 store 登记后进入文件列表，可直接下载。

import json
import logging
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path, PurePosixPath, PureWindowsPath

from app.agent.config import (
    doc_workspace_dir,
    pptx_skill_dir,
    pptx_skill_enabled,
    pptx_skill_python,
    pptx_skill_timeout,
)
from app.agent.documents import store
from app.agent.documents.registry import ToolError, current_session, current_user, remember_created

logger = logging.getLogger(__name__)

# 只放行"生成/修改一份 PPT 需要"的确定性命令；update-repo / image-gen / svg-editor
# 这类会联网、起服务或改动仓库的不给模型调用
ALLOWED_COMMANDS = {
    "config",
    "project",
    "svg-quality-check",
    "finalize-svg",
    "text-measure",
    "svg-to-pptx",
    # 改已有 PPT（Edit Native PPTX 路线）
    "pptx-to-svg",
    "svg-authoring-view",
    "pptx-delivery-check",
    "ppt-to-md",
}

# 允许写入沙箱的文本类型：模型自己画页面靠这些
ALLOWED_SUFFIXES = {".svg", ".md", ".txt", ".json"}

MAX_OUTPUT_CHARS = 4000
MAX_DOC_CHARS = 8000
MAX_TEXT_BYTES = 2 * 1024 * 1024


def sandbox_dir(user_id: str) -> Path:
    """该用户的 ppt-master 工作目录，与上传文件的目录同级但互相独立。"""
    path = Path(doc_workspace_dir()) / store._safe_segment(user_id) / "pptx"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _resolve_in_sandbox(user_id: str, relative: str) -> Path:
    root = sandbox_dir(user_id).resolve()
    candidate = (root / relative).resolve()
    if candidate != root and root not in candidate.parents:
        raise ToolError(f"路径越出了工作目录：{relative}")
    return candidate


def _truncate(text: str, limit: int = MAX_OUTPUT_CHARS) -> str:
    text = text or ""
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n…（输出过长，已截断，共 {len(text)} 字符）"


def list_outputs(user_id: str) -> list[str]:
    """沙箱里的产物，供模型确认自己生成了什么。"""
    root = sandbox_dir(user_id)
    items = []
    for path in sorted(root.rglob("*")):
        if path.is_file() and path.suffix.lower() in {".pptx", ".svg"}:
            items.append(str(path.relative_to(root)).replace(os.sep, "/"))
    return items[:50]


def _local_argv(command: str, args: list[str]) -> list[str]:
    """拼出本地模式的命令行：直接跑仓库里的 cli.py，版本永远等于仓库这份。

    依赖要提前装好（`.claude/skills/ppt-master/requirements.txt`）；
    解释器默认用后端进程自己的，可用 PPTX_SKILL_PYTHON 指定别的环境。
    """
    entry = pptx_skill_dir() / "cli.py"
    if not entry.is_file():
        raise ToolError(
            f"找不到 ppt-master 入口：{entry}；"
            "检查 PPTX_SKILL_DIR 配置，或确认技能目录已随仓库克隆完整"
        )
    python = pptx_skill_python() or sys.executable
    return [python, str(entry), command, *args]


def run(command: str, args: list[str] | None = None) -> dict:
    """执行一条 ppt-master 子命令，返回退出码与输出。"""
    user_id = current_user()
    if not user_id:
        raise ToolError("当前没有用户上下文，无法执行命令")
    if not pptx_skill_enabled():
        raise ToolError("ppt-master 能力未开启（PPTX_SKILL_ENABLED=0）")
    if command not in ALLOWED_COMMANDS:
        raise ToolError(f"不允许执行该命令：{command}，可用：{', '.join(sorted(ALLOWED_COMMANDS))}")

    clean = [str(item) for item in (args or [])]
    for item in clean:
        if item.startswith("-"):
            continue
        # 后端运行在 Windows，但模型可能给出 POSIX 风格的 /etc/passwd。
        # 两种路径语法都检查，避免某个平台的绝对路径被另一个平台当普通字符串放行。
        posix_path = PurePosixPath(item)
        windows_path = PureWindowsPath(item)
        if (
            posix_path.is_absolute()
            or windows_path.is_absolute()
            or ".." in posix_path.parts
            or ".." in windows_path.parts
        ):
            raise ToolError(f"参数里不允许出现绝对路径或上级目录：{item}")

    work = sandbox_dir(user_id)
    argv = _local_argv(command, clean)
    env = os.environ.copy()

    try:
        proc = subprocess.run(
            argv,
            cwd=work,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=pptx_skill_timeout(),
            env=env,
        )
    except FileNotFoundError:
        raise ToolError(f"找不到解释器：{argv[0]}，检查 PPTX_SKILL_PYTHON 配置")
    except subprocess.TimeoutExpired:
        raise ToolError(f"命令执行超时（>{int(pptx_skill_timeout())} 秒），可换更小的任务重试")

    ok = proc.returncode == 0
    return {
        "ok": ok,
        "summary": f"{command} {'成功' if ok else '失败（退出码 %d）' % proc.returncode}",
        "exit_code": proc.returncode,
        "stdout": _truncate(proc.stdout),
        "stderr": _truncate(proc.stderr),
        "outputs": list_outputs(user_id),
    }


def write_text(filename: str, content: str) -> dict:
    """把一个文本文件写进沙箱（模型自己画 SVG 页面时使用）。"""
    user_id = current_user()
    if not user_id:
        raise ToolError("当前没有用户上下文，无法写入文件")

    name = _write_one(user_id, filename, content)
    return {"summary": f"已写入 {name}", "outputs": list_outputs(user_id)}


def write_texts(files: list[dict]) -> dict:
    """一次写入多个文本文件（整套页面一次落地，省掉逐页往返）。"""
    user_id = current_user()
    if not user_id:
        raise ToolError("当前没有用户上下文，无法写入文件")
    if not files:
        raise ToolError("files 不能为空")

    names = [_write_one(user_id, item.get("filename"), item.get("content")) for item in files]
    return {
        "summary": f"已写入 {len(names)} 个文件",
        "files": names,
        "outputs": list_outputs(user_id),
    }


def _write_one(user_id: str, filename: str, content: str) -> str:
    name = (filename or "").strip()
    if not name:
        raise ToolError("filename 不能为空")

    suffix = Path(name).suffix.lower()
    if suffix not in ALLOWED_SUFFIXES:
        raise ToolError(f"只能写入 {'、'.join(sorted(ALLOWED_SUFFIXES))} 文件")

    data = (content or "").encode("utf-8")
    if len(data) > MAX_TEXT_BYTES:
        raise ToolError("文件内容超过 2MB 上限")

    target = _resolve_in_sandbox(user_id, name)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    return name


def list_docs() -> list[str]:
    """技能自带的 Markdown 文档清单，供模型先看有哪些再决定读哪份。"""
    from app.agent.config import pptx_skill_dir

    root = pptx_skill_dir()
    if not root.is_dir():
        return []
    return sorted(
        str(path.relative_to(root)).replace(os.sep, "/") for path in root.rglob("*.md")
    )


def read_doc(name: str) -> dict:
    """读取 ppt-master 的说明文档（模型按需加载，避免整份塞进上下文）。"""
    from app.agent.config import pptx_skill_dir

    relative = (name or "").strip().lstrip("/")
    if not relative:
        docs = list_docs()
        return {
            "summary": f"技能目录下共有 {len(docs)} 份文档，挑一份再读",
            "docs": docs[:60],
        }

    root = pptx_skill_dir().resolve()
    if not root.is_dir():
        raise ToolError(f"找不到 ppt-master 目录：{root}")

    target = (root / relative).resolve()
    if root not in target.parents:
        raise ToolError(f"路径越出了技能目录：{name}")
    if target.suffix.lower() != ".md":
        raise ToolError("只能读取 .md 文档")
    if not target.is_file():
        raise ToolError(f"文档不存在：{name}，可以先传空 name 看看有哪些文档")

    text = target.read_text(encoding="utf-8", errors="replace")
    return {
        "summary": f"已读取 {relative}",
        "path": str(target.relative_to(root)).replace(os.sep, "/"),
        "content": _truncate(text, MAX_DOC_CHARS),
    }


def export(filename: str) -> dict:
    """把沙箱里的 .pptx 登记成系统文件，用户可在列表里下载。"""
    user_id = current_user()
    if not user_id:
        raise ToolError("当前没有用户上下文，无法导出文件")

    name = (filename or "").strip()
    if not name:
        raise ToolError("filename 不能为空")
    if Path(name).suffix.lower() != ".pptx":
        raise ToolError("只能导出 .pptx 文件")

    path = _resolve_in_sandbox(user_id, name)
    if not path.is_file():
        raise ToolError(f"文件不存在：{name}（可用 outputs 里的相对路径）")

    info = store.save_bytes(
        user_id=user_id,
        original_name=Path(name).name,
        ext="pptx",
        content=path.read_bytes(),
        source="generated",
        session_id=current_session(),
    )
    remember_created(info["file_id"])
    return {
        "summary": f"已导出 {info['original_name']}，用户可在文件列表下载",
        "file_id": info["file_id"],
        "name": info["original_name"],
        "size": info["size"],
    }


def render(directory: str, output: str = "") -> dict:
    """把目录里的 SVG 页面转成 PPTX 并登记为系统文件：转换 + 导出一步完成。

    ppt-master 的免锁导出（--quick-generate）要求目录下有 svg_output/，
    而模型通常把页面直接写在目录里，所以这里先把页面归位再转换。
    """
    user_id = current_user()
    if not user_id:
        raise ToolError("当前没有用户上下文，无法生成 PPT")

    name = (output or "").strip() or "deck.pptx"
    if not name.lower().endswith(".pptx"):
        name = f"{name}.pptx"

    project = _prepare_svg_output(user_id, directory)
    # 免锁导出要求先有一份通过的质检报告，导出器会读它
    check = run(
        "svg-quality-check",
        [project, "--quick-generate", "--canonical-authoring", "--stage", "final", "--json"],
    )
    if not check["ok"]:
        raise ToolError(f"页面质检未通过：{check['stdout'] or check['stderr'] or '未知错误'}")

    result = run("svg-to-pptx", [project, "-o", name, "--quick-generate"])
    if not result["ok"]:
        raise ToolError(f"转换失败：{result['stderr'] or result['stdout'] or '未知错误'}")

    # 套用学校模板时，导出后给每页左上角贴校徽（不依赖模型自己放图）
    from app.agent.documents import branding
    from app.agent.documents.registry import template_enabled

    # svg-to-pptx 把 -o 文件写进 project 目录，不是沙箱根目录。
    # 后续贴校徽和登记文件必须使用同一个相对路径，否则磁盘有文件但前端列表看不到。
    output_path = name if project == "." else f"{project.rstrip('/')}/{name}"

    if template_enabled():
        target = _resolve_in_sandbox(user_id, output_path)
        if target.is_file():
            try:
                branding.stamp_logo_on_pptx(target)
            except Exception:
                logger.exception("给 PPT 贴校徽失败 name=%s", name)

    exported = export(output_path)
    return {
        "summary": exported["summary"],
        "file_id": exported["file_id"],
        "name": exported["name"],
        "size": exported["size"],
        "log": _truncate(result["stdout"], 800),
    }


def _prepare_svg_output(user_id: str, directory: str) -> str:
    """确保目录里有 svg_output/ 且其中至少有一个 .svg，返回相对沙箱的目录。"""
    relative = (directory or "").strip().strip("/") or "."
    root = _resolve_in_sandbox(user_id, relative)
    if not root.is_dir():
        raise ToolError(f"目录不存在：{directory}")

    # 模型按提示通常直接写 svg_output/P01.svg，并把 svg_output 传进来。
    # CLI 要的是 svg_output 的父目录；若继续在里面建同名目录会重复生成和质检。
    if root.name.lower() == "svg_output" and any(root.glob("*.svg")):
        parent = PurePosixPath(relative).parent.as_posix()
        return parent or "."

    svg_dir = root / "svg_output"
    svg_dir.mkdir(parents=True, exist_ok=True)

    pages = sorted(path for path in root.glob("*.svg") if path.is_file())
    for page in pages:
        target = svg_dir / page.name
        if not target.exists():
            target.write_bytes(page.read_bytes())

    if not any(svg_dir.glob("*.svg")):
        raise ToolError(f"{directory} 里没有找到 SVG 页面，请先用 pptx_write_file 写页面")

    return relative


# ---------------------------------------------------------------- 改已有 PPT
#
# 走 ppt-master 的 Edit Native PPTX 路线：pptx-to-svg --roundtrip 把原 deck 拆成
#「每页一个可编辑 SVG + 原生兜底」，没动过的页面导出时按原生 XML 原样还原，
# 所以改几页不会把整份版式重画掉。

MAX_PAGE_CHARS = 12000


def prepare_brand_logo(user_id: str) -> str | None:
    """把校徽图片复制进用户沙箱，返回相对路径；没有图片时返回 None。

    模型画 SVG 页面时用它做每页左上角的校徽，路径相对沙箱根目录。
    """
    from app.agent.documents.branding import LOGO_PATH

    if not user_id or not LOGO_PATH.is_file():
        return None

    target = sandbox_dir(user_id) / "assets" / "school_logo.png"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(LOGO_PATH.read_bytes())
    return "assets/school_logo.png"


def _slug(text: str) -> str:
    """把文件名转成能用在路径里的短标识；中文原样保留，其余非法字符去掉。"""
    cleaned = re.sub(r"[^\w一-鿿-]", "", text or "")[:32].strip("-_")
    return cleaned or "deck"


def _page_rel(workspace: str, page: str) -> str:
    """页面参数转成工作区里的相对路径；允许只写 slide_03 这样的页名。"""
    name = (page or "").strip().lstrip("/")
    if not name:
        raise ToolError("page 不能为空，例如 slide_01.svg")
    if not name.lower().endswith(".svg"):
        name += ".svg"
    return f"{workspace}/authoring-svg-flat/{name}"


def _read_summary(user_id: str, workspace: str) -> dict:
    """读工作区的 authoring_summary.json；读不到就返回空字典。"""
    path = _resolve_in_sandbox(user_id, f"{workspace}/authoring-svg-flat/authoring_summary.json")
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def edit_open(user_id: str, source: Path, name: str) -> dict:
    """把用户上传的 pptx 导入成 round-trip 工作区，返回工作区路径与页面清单。"""
    if not user_id:
        raise ToolError("当前没有用户上下文，无法修改 PPT")
    if not pptx_skill_enabled():
        raise ToolError("ppt-master 能力未开启（PPTX_SKILL_ENABLED=0）")

    # 每次导入一个独立目录，避免改同一份文件时互相覆盖
    slug = f"{_slug(Path(name).stem)}-{datetime.now().strftime('%m%d%H%M%S')}"
    source_rel = f"imports/{slug}.pptx"
    target = _resolve_in_sandbox(user_id, source_rel)
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, target)

    workspace = f"projects/{slug}"
    result = run(
        "pptx-to-svg",
        [source_rel, "-o", workspace, "--inheritance-mode", "both", "--roundtrip"],
    )
    if not result["ok"]:
        raise ToolError(
            "导入原 PPT 失败：" + (result["stderr"] or result["stdout"] or "未知错误")
        )

    roster = _read_summary(user_id, workspace)
    return {
        "summary": f"已建立工作区 {workspace}",
        "workspace": workspace,
        "roster": _truncate(json.dumps(roster, ensure_ascii=False), 4000),
        "log": _truncate(result["stdout"], 600),
    }


def edit_summary(user_id: str, workspace: str) -> dict:
    """重新读取工作区清单，确认页面与素材有没有改动。"""
    roster = _read_summary(user_id, workspace)
    if not roster:
        raise ToolError(f"读不到清单：{workspace}/authoring-svg-flat/authoring_summary.json")
    return {
        "summary": "已读取工作区清单",
        "roster": _truncate(json.dumps(roster, ensure_ascii=False), 6000),
    }


def edit_read_page(user_id: str, workspace: str, page: str) -> dict:
    """读取工作区里某一页的 SVG 原文，改之前必须先读。"""
    path = _resolve_in_sandbox(user_id, _page_rel(workspace, page))
    if not path.is_file():
        raise ToolError(f"页面不存在：{page}（页名形如 slide_01.svg）")

    text = path.read_text(encoding="utf-8", errors="replace")
    return {
        "summary": f"已读取 {page}",
        "page": page,
        "truncated": len(text) > MAX_PAGE_CHARS,
        "content": _truncate(text, MAX_PAGE_CHARS),
    }


def edit_write_page(user_id: str, workspace: str, page: str, content: str) -> dict:
    """把改好的 SVG 写回某一页；只能写工作区里的 .svg。"""
    name = _write_one(user_id, _page_rel(workspace, page), content)
    return {"summary": f"已保存 {page}", "page": page, "path": name}


def edit_check(user_id: str, workspace: str) -> dict:
    """刷新页面清单并跑 round-trip 质检，返回两段输出。"""
    view = run("svg-authoring-view", [f"{workspace}/authoring-svg-flat", "--refresh-summary"])
    check = run("svg-quality-check", [workspace, "--roundtrip", "--json"])

    ok = bool(view["ok"] and check["ok"])
    return {
        "ok": ok,
        "summary": "质检通过" if ok else "质检未通过，按下面的输出修正后再试",
        "view": _truncate(view["stdout"] or view["stderr"], 800),
        "check": _truncate(check["stdout"] or check["stderr"], 3000),
    }


def edit_export(user_id: str, workspace: str, output: str = "") -> dict:
    """round-trip 导出成 pptx，登记进文件列表，并跑一遍交付验收。"""
    if not user_id:
        raise ToolError("当前没有用户上下文，无法导出文件")

    result = run("svg-to-pptx", [workspace, "--roundtrip"])
    if not result["ok"]:
        raise ToolError("导出失败：" + (result["stderr"] or result["stdout"] or "未知错误"))

    produced = _latest_export(user_id, workspace)
    if produced is None:
        raise ToolError("导出命令成功，但没有在 exports/ 里找到 .pptx")

    info = store.save_bytes(
        user_id=user_id,
        original_name=(output or Path(produced).name),
        ext="pptx",
        content=_resolve_in_sandbox(user_id, produced).read_bytes(),
        source="generated",
        session_id=current_session(),
    )
    remember_created(info["file_id"])

    delivery = run("pptx-delivery-check", [produced])
    return {
        "summary": f"已导出 {info['original_name']}，用户可在文件列表下载",
        "file_id": info["file_id"],
        "name": info["original_name"],
        "receipt": _truncate(result["stdout"], 600),
        "delivery": _truncate(delivery["stdout"] or delivery["stderr"], 800),
    }


def _latest_export(user_id: str, workspace: str) -> str | None:
    """exports/ 里最新生成的 .pptx，返回相对沙箱的路径。"""
    folder = _resolve_in_sandbox(user_id, f"{workspace}/exports")
    if not folder.is_dir():
        return None
    files = sorted(folder.glob("*.pptx"), key=lambda p: p.stat().st_mtime, reverse=True)
    if not files:
        return None
    return f"{workspace}/exports/{files[0].name}"
