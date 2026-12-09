# 知识库命令行：在 backend/ 目录下执行
#   python -m app.agent.knowledge.cli ingest <路径> [--title 标题] [--roles student,teacher]
#   python -m app.agent.knowledge.cli list [--failed]
#   python -m app.agent.knowledge.cli remove <doc_id>
#   python -m app.agent.knowledge.cli download
#   python -m app.agent.knowledge.cli rebuild
#   python -m app.agent.knowledge.cli status

import argparse
import json
import sys

from app.agent.knowledge import (
    backup,
    doctor,
    downloader,
    embeddings,
    eval as eval_mod,
    ingest,
    seed,
)


def _print(value) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=None))


def _roles(raw: str | None) -> list[str]:
    return [item.strip() for item in (raw or "").split(",") if item.strip()]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="知识库向量索引与文件入库")
    parser.add_argument(
        "command",
        choices=[
            "ingest",
            "list",
            "remove",
            "retry",
            "backup",
            "restore",
            "download",
            "rebuild",
            "status",
            "doctor",
            "versions",
            "eval",
        ],
    )
    parser.add_argument(
        "target",
        nargs="?",
        help="ingest 的路径、remove / retry 的 doc_id，或 backup / restore 的目录",
    )
    parser.add_argument("--title", help="ingest 时展示用的标题")
    parser.add_argument("--roles", help="逗号分隔的可见角色，留空表示所有登录用户可见")
    parser.add_argument("--department", help="归属学院名称，留空表示全校公开")
    parser.add_argument("--failed", action="store_true", help="list 只看失败记录；retry 批量重试失败记录")
    parser.add_argument("--force", action="store_true", help="restore 时确认覆盖当前索引")
    parser.add_argument("--dry-run", action="store_true", help="ingest 只解析清洗切块，不落库不编码")
    parser.add_argument(
        "--allow-truncate", action="store_true", help="ingest 切块超限时允许截断入库"
    )
    parser.add_argument("--file", help="eval 使用的评测集 JSON")
    parser.add_argument("--k", type=int, default=5, help="eval 的 recall@k，默认 5")
    parser.add_argument(
        "--model",
        choices=["embedding", "rerank"],
        default="embedding",
        help="download 下载哪个模型",
    )
    parser.add_argument(
        "--only-outdated", action="store_true", help="rebuild 只重跑解析器版本落后的文件"
    )
    parser.add_argument("--fix", action="store_true", help="doctor 清理孤儿块")
    # ---- 版本参数（ingest）----
    parser.add_argument("--group", help="文档族 ID，留空按标题自动派生")
    parser.add_argument("--version-label", help="版次/期别标签，如 2026级 / 2024版")
    parser.add_argument("--grades", help="适用年级，逗号分隔，如 2024级,2025级")
    parser.add_argument("--effective-from", help="生效起始，YYYY-MM-DD 或年份")
    parser.add_argument("--effective-to", help="生效结束，YYYY-MM-DD 或年份")
    parser.add_argument(
        "--replace-mode",
        choices=["parallel", "supersede", "overwrite"],
        default="parallel",
        help="版本替换方式，默认 parallel",
    )
    parser.add_argument("--replace", help="overwrite 时被替换的 doc_id")
    args = parser.parse_args(argv)

    if args.command == "download":
        try:
            if args.model == "rerank":
                result = downloader.download_rerank_model()
            else:
                result = downloader.download_model()
        except downloader.DownloadError as exc:
            _print({"ok": False, "error": str(exc)})
            return 1
        _print(result)
        return 0

    if args.command == "ingest":
        if not args.target:
            _print({"ok": False, "error": "请给出要导入的文件或目录"})
            return 1
        if args.dry_run:
            try:
                result = ingest.dry_run(args.target)
            except ingest.IngestError as exc:
                _print({"ok": False, "error": str(exc)})
                return 1
            _print(result)
            return 0
        try:
            results = ingest.ingest_many(
                args.target,
                title=args.title,
                roles=_roles(args.roles),
                department=args.department,
                allow_truncate=args.allow_truncate,
                group_id=args.group,
                version_label=args.version_label,
                grades=args.grades,
                effective_from=args.effective_from,
                effective_to=args.effective_to,
                replace_mode=args.replace_mode,
                replace_doc_id=args.replace,
            )
        except ingest.IngestError as exc:
            _print({"ok": False, "error": str(exc)})
            return 1
        _print(results)
        return 0 if all(item.get("ok") for item in results) else 1

    if args.command == "list":
        from app.auth import departments

        items = ingest.list_docs(status="failed" if args.failed else None)
        for item in items:
            item["department_name"] = departments.name_for(item.get("department_id"))
        _print(items)
        return 0

    if args.command == "backup":
        if not args.target:
            _print({"ok": False, "error": "请给出备份目录"})
            return 1
        try:
            result = backup.backup(args.target)
        except Exception as exc:
            _print({"ok": False, "error": str(exc)})
            return 1
        _print(result)
        return 0

    if args.command == "restore":
        if not args.target:
            _print({"ok": False, "error": "请给出备份目录"})
            return 1
        try:
            result = backup.restore(args.target, force=args.force)
        except backup.BackupError as exc:
            _print({"ok": False, "error": str(exc)})
            return 1
        _print(result)
        return 0

    if args.command == "retry":
        if args.failed:
            results = ingest.retry_failed()
            _print(results)
            return 0 if all(item.get("ok") for item in results) else 1
        if not args.target:
            _print({"ok": False, "error": "请给出要重试的 doc_id，或用 --failed 重试全部失败文件"})
            return 1
        try:
            result = ingest.retry_doc(args.target)
        except ingest.IngestError as exc:
            _print({"ok": False, "error": str(exc)})
            return 1
        _print(result)
        return 0

    if args.command == "remove":
        if not args.target:
            _print({"ok": False, "error": "请给出要删除的 doc_id"})
            return 1
        try:
            result = ingest.remove_doc(args.target)
        except ingest.IngestError as exc:
            _print({"ok": False, "error": str(exc)})
            return 1
        _print(result)
        return 0

    if args.command == "versions":
        from app.agent.knowledge import files_store

        if not args.target:
            _print({"ok": True, "items": files_store.list_groups()})
            return 0
        group = files_store.list_group(args.target)
        _print(
            {
                "ok": True,
                "doc_group_id": args.target,
                "versions": [
                    {
                        "doc_id": item["doc_id"],
                        "version_no": item["version_no"],
                        "version_label": item["version_label"],
                        "applicable_grades": item["applicable_grades"],
                        "effective_from": item["effective_from"],
                        "effective_to": item["effective_to"],
                        "lifecycle_status": item["lifecycle_status"],
                        "status": item["status"],
                    }
                    for item in group
                ],
            }
        )
        return 0 if group else 1

    if args.command == "doctor":
        report = doctor.diagnose()
        if args.fix:
            report["fixed"] = doctor.fix_orphans()
            report = doctor.diagnose() | {"fixed": report["fixed"]}
        _print(report)
        return 0 if report.get("ok") else 1

    if args.command == "rebuild":
        try:
            result = seed.rebuild(only_outdated=args.only_outdated)
        except embeddings.EmbeddingUnavailable as exc:
            _print({"ok": False, "error": str(exc)})
            return 1
        _print({"ok": True, **result})
        return 0

    if args.command == "eval":
        try:
            cases = eval_mod.load_cases(args.file)
        except Exception as exc:
            _print({"ok": False, "error": f"评测集读取失败：{exc}"})
            return 1
        result = eval_mod.evaluate(cases, limit=max(1, args.k))
        _print(result)
        # 权限泄露单独用非零退出码，方便脚本里直接判断
        return 1 if result["leak"] else 0

    _print(seed.status())
    return 0


if __name__ == "__main__":
    sys.exit(main())
