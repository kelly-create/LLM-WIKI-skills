from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


REPO = Path(__file__).resolve().parents[1]
WIKI = REPO / "scripts" / "wiki.py"
TODAY = __import__("datetime").date.today().isoformat()


def run_cli(args, cwd, input_text=None):
    env = {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}
    return subprocess.run([sys.executable, str(WIKI), *args], cwd=str(cwd), input=input_text,
                          capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, timeout=60)


def cli_json(test, args, cwd, input_text=None, expected_code=0):
    result = run_cli(args, cwd, input_text)
    test.assertEqual(expected_code, result.returncode, result.stdout + result.stderr)
    return json.loads(result.stdout)


def tree_bytes(root: Path):
    return {path.relative_to(root).as_posix(): path.read_bytes()
            for path in root.rglob("*") if path.is_file()}


def legacy_files(root: Path):
    files = {
        "raw/evidence.txt": "原始证据。\n",
        "raw/memory/index.md": "# Memory Sources\n\nChronological observations and unpromoted source material.\n",
        "schema/AGENTS.md": "# Project Knowledge Base Rules\n\n- Project key: TODO\n- Knowledge-base root: TODO\n- Maintainer: TODO\n",
        "wiki/index.md": "# Knowledge Index\n\n- old index entry\n",
        "wiki/cards/legacy.md": (
            "# 旧卡片\n\n"
            f"- Status: active\n- Confidence: verified\n- Scope: test\n- Source: raw/evidence.txt\n"
            f"- Last verified: {TODAY}\n- Tags: legacy\n\n## Claim\n\n旧知识仍然可读。\n"
        ),
    }
    for relative, text in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return files


def make_dir_link(link: Path, target: Path):
    if os.name == "nt":
        result = subprocess.run(f'cmd /c mklink /J "{link}" "{target}"', shell=True, capture_output=True, text=True)
        if result.returncode:
            os.symlink(target, link, target_is_directory=True)
    else:
        os.symlink(target, link, target_is_directory=True)


def remove_dir_link(link: Path):
    try:
        os.rmdir(link)
    except OSError:
        link.unlink(missing_ok=True)


class ProjectMemoryCliTests(unittest.TestCase):
    def test_empty_project_init_exact_layout_and_git_ignore(self):
        with tempfile.TemporaryDirectory(prefix="wiki-empty-") as name:
            root = Path(name)
            for command in ("search", "preflight"):
                args = [command, ".", "--query", "任意查询", "--format", "json"]
                if command == "preflight":
                    args += ["--context", "-"]
                result = run_cli(args, root, "{}" if command == "preflight" else None)
                self.assertEqual(2, result.returncode)
                self.assertEqual("error", json.loads(result.stdout)["status"])
            self.assertEqual([], os.listdir(root))

            response = cli_json(self, ["init", ".", "--format", "json"], root)
            self.assertEqual("ok", response["status"])
            self.assertEqual("project", response["root_mode"])
            self.assertTrue(response["project_id"])
            self.assertEqual({"raw", "schema", "wiki"}, set(os.listdir(root)))
            self.assertFalse((root / "knowledge-base").exists())
            self.assertFalse((root / ".gitignore").exists())
            self.assertFalse((root / "AGENTS.md").exists())
            self.assertFalse((root / "CLAUDE.md").exists())
            ignore = (root / "schema/.gitignore").read_text(encoding="utf-8")
            self.assertIn(".state/", ignore.splitlines())

            for command in ("check", "doctor"):
                checked = cli_json(self, [command, ".", "--format", "json"], root)
                self.assertTrue(checked["healthy"])
                self.assertEqual(2, checked["schema_version"])

            if shutil.which("git"):
                init = subprocess.run(["git", "init", "-q"], cwd=root, capture_output=True, text=True)
                self.assertEqual(0, init.returncode, init.stderr)
                ignored = subprocess.run(["git", "check-ignore", "-q", "schema/.state/writer.lock"], cwd=root)
                self.assertEqual(0, ignored.returncode)
                status = subprocess.run(["git", "status", "--porcelain", "--untracked-files=all"],
                                        cwd=root, capture_output=True, text=True, encoding="utf-8")
                self.assertEqual(0, status.returncode, status.stderr)
                self.assertNotIn("schema/.state", status.stdout)

    def test_existing_project_preserves_sources_and_ignores_unrelated_files(self):
        with tempfile.TemporaryDirectory(prefix="wiki-project-") as name:
            root = Path(name)
            environment_value = "synthetic" + "-credential-" * 3
            initial = {
                "src/main.py": b"def main():\n    return 0\n",
                "pyproject.toml": b"[project]\nname = 'demo'\n",
                "README.md": b"# Demo\n",
                "config/settings.yaml": b"mode: production\n",
                ".env": ("API_" + "KEY=" + environment_value + "\n").encode("utf-8"),
                ".gitignore": b"node_modules/\n",
                ".hidden/state.txt": b"keep hidden bytes\n",
                "docs/guide.md": b"# Guide\r\nCRLF preserved\r\n",
            }
            for relative, data in initial.items():
                path = root / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
            before = tree_bytes(root)
            names_before = set(os.listdir(root))

            response = cli_json(self, ["init", ".", "--format", "json"], root)
            self.assertEqual("project", response["root_mode"])
            self.assertEqual({"raw", "schema", "wiki"}, set(os.listdir(root)) - names_before)
            after = tree_bytes(root)
            for relative, data in before.items():
                self.assertEqual(data, after[relative])

            for command in ("check", "doctor"):
                checked = cli_json(self, [command, ".", "--format", "json"], root)
                self.assertTrue(checked["healthy"])
                self.assertFalse(any(d["code"] in {"extra_root_entry", "possible_secret"} for d in checked["diagnostics"]))

            strict = cli_json(self, ["check", ".", "--strict-root", "--format", "json"], root, expected_code=1)
            self.assertFalse(strict["healthy"])
            self.assertTrue(any(d["code"] == "extra_root_entry" for d in strict["diagnostics"]))

        with tempfile.TemporaryDirectory(prefix="wiki-strict-") as name:
            root = Path(name)
            (root / "src").mkdir()
            (root / "src/app.py").write_text("x = 1\n", encoding="utf-8")
            before = tree_bytes(root)
            failed = cli_json(self, ["init", ".", "--strict-root", "--format", "json"], root, expected_code=2)
            self.assertEqual("error", failed["status"])
            self.assertEqual(before, tree_bytes(root))
            self.assertEqual({"src"}, set(os.listdir(root)))

    def test_repeat_init_preserves_identity_edits_evidence_and_force(self):
        with tempfile.TemporaryDirectory(prefix="wiki-repeat-") as name:
            root = Path(name)
            first = cli_json(self, ["init", ".", "--format", "json"], root)
            payload = {"title": "配置模板决策", "kind": "decision", "content": "配置统一由模板生成。", "tags": ["配置"]}
            recorded = cli_json(self, ["record", ".", "--input", "-", "--operation-id", "repeat-seed-1",
                                       "--format", "json"], root, json.dumps(payload, ensure_ascii=False))
            overview = root / "wiki/overview.md"
            overview.write_text(overview.read_text(encoding="utf-8") + "\n用户维护的补充说明。\n", encoding="utf-8")
            index = root / "wiki/index.md"
            index.write_text(index.read_text(encoding="utf-8") + "\n人工导航备注。\n", encoding="utf-8")
            before = tree_bytes(root)
            config_before = (root / "schema/wiki.json").read_bytes()
            evidence_before = (root / "raw/memory/repeat-seed-1.json").read_bytes()
            self.assertTrue((root / recorded["path"]).is_file())

            again = cli_json(self, ["init", ".", "--format", "json"], root)
            forced = cli_json(self, ["init", ".", "--force", "--format", "json"], root)
            self.assertEqual(first["project_id"], again["project_id"])
            self.assertEqual(first["project_id"], forced["project_id"])
            self.assertEqual("project", again["root_mode"])
            self.assertTrue(any(d["code"] == "force_preserves_existing_knowledge" for d in forced["diagnostics"]))
            self.assertEqual([], again["created"])
            self.assertEqual([], forced["created"])
            self.assertEqual(config_before, (root / "schema/wiki.json").read_bytes())
            self.assertEqual(evidence_before, (root / "raw/memory/repeat-seed-1.json").read_bytes())
            self.assertEqual(before, tree_bytes(root))

    def test_init_conflicts_leave_no_side_effects_and_empty_dirs_allowed(self):
        with tempfile.TemporaryDirectory(prefix="wiki-conflict-file-") as name:
            root = Path(name)
            (root / "raw").write_text("business data\n", encoding="utf-8")
            before = tree_bytes(root)
            failed = cli_json(self, ["init", ".", "--format", "json"], root, expected_code=2)
            self.assertIn("conflict", failed["diagnostics"][0]["message"])
            self.assertEqual(before, tree_bytes(root))
            self.assertEqual({"raw"}, set(os.listdir(root)))

        with tempfile.TemporaryDirectory(prefix="wiki-conflict-dir-") as name:
            root = Path(name)
            (root / "wiki").mkdir()
            (root / "wiki/notes.txt").write_text("unrelated notes\n", encoding="utf-8")
            before = tree_bytes(root)
            failed = cli_json(self, ["init", ".", "--format", "json"], root, expected_code=2)
            self.assertIn("conflict", failed["diagnostics"][0]["message"])
            self.assertEqual(before, tree_bytes(root))
            self.assertEqual({"wiki"}, set(os.listdir(root)))

        with tempfile.TemporaryDirectory(prefix="wiki-conflict-link-") as name:
            base = Path(name)
            root, target = base / "project", base / "outside"
            root.mkdir()
            target.mkdir()
            (target / "keep.txt").write_text("keep\n", encoding="utf-8")
            make_dir_link(root / "schema", target)
            try:
                failed = cli_json(self, ["init", ".", "--format", "json"], root, expected_code=2)
                self.assertIn("conflict", failed["diagnostics"][0]["message"])
                self.assertEqual({"schema"}, set(os.listdir(root)))
                self.assertEqual({"keep.txt"}, set(os.listdir(target)))
                self.assertEqual("keep\n", (target / "keep.txt").read_text(encoding="utf-8"))
            finally:
                remove_dir_link(root / "schema")

        with tempfile.TemporaryDirectory(prefix="wiki-conflict-target-") as name:
            root = Path(name)
            (root / "schema").mkdir()
            (root / "schema/AGENTS.md").mkdir()
            (root / "schema/AGENTS.md/keep.txt").write_text("keep\n", encoding="utf-8")
            before = tree_bytes(root)
            failed = cli_json(self, ["init", ".", "--format", "json"], root, expected_code=2)
            self.assertIn("conflict", failed["diagnostics"][0]["message"])
            self.assertEqual(before, tree_bytes(root))
            self.assertEqual({"schema"}, set(os.listdir(root)))

        with tempfile.TemporaryDirectory(prefix="wiki-conflict-legacy-") as name:
            root = Path(name)
            (root / "src").mkdir()
            (root / "src/app.py").write_text("x = 1\n", encoding="utf-8")
            legacy_files(root / "knowledge-base")
            before = tree_bytes(root)
            failed = cli_json(self, ["init", ".", "--format", "json"], root, expected_code=2)
            self.assertIn("knowledge-base", failed["diagnostics"][0]["message"])
            self.assertEqual(before, tree_bytes(root))
            self.assertEqual({"src", "knowledge-base"}, set(os.listdir(root)))
            self.assertFalse((root / "raw").exists())
            self.assertFalse((root / "knowledge-base/schema/wiki.json").exists())

        with tempfile.TemporaryDirectory(prefix="wiki-empty-dirs-") as name:
            root = Path(name)
            for layer in ("raw", "schema", "wiki"):
                (root / layer).mkdir()
            response = cli_json(self, ["init", ".", "--format", "json"], root)
            self.assertEqual("ok", response["status"])
            self.assertEqual({"raw", "schema", "wiki"}, set(os.listdir(root)))
            self.assertTrue(cli_json(self, ["check", ".", "--format", "json"], root)["healthy"])

        with tempfile.TemporaryDirectory(prefix="wiki-business-markers-") as name:
            root = Path(name)
            (root / "schema").mkdir()
            (root / "schema/AGENTS.md").write_text("# Project Knowledge Base Rules\n\nBusiness-owned schema rules.\n", encoding="utf-8")
            (root / "raw").mkdir()
            (root / "raw/images.csv").write_text("id,path\n1,a.png\n", encoding="utf-8")
            before = tree_bytes(root)
            failed = cli_json(self, ["init", ".", "--format", "json"], root, expected_code=2)
            self.assertIn("conflict", failed["diagnostics"][0]["message"])
            self.assertEqual(before, tree_bytes(root))
            self.assertEqual({"raw", "schema"}, set(os.listdir(root)))
            self.assertFalse((root / "wiki").exists())
            self.assertFalse((root / "schema/wiki.json").exists())

        with tempfile.TemporaryDirectory(prefix="wiki-parallel-residue-") as name:
            root = Path(name)
            cli_json(self, ["init", ".", "--format", "json"], root)
            before = tree_bytes(root)
            failed = cli_json(self, ["init", "knowledge-base", "--project-root", ".", "--format", "json"],
                              root, expected_code=2)
            self.assertIn("conflict", failed["diagnostics"][0]["message"])
            self.assertFalse((root / "knowledge-base").exists())
            self.assertEqual(before, tree_bytes(root))

    def test_legacy_library_usable_in_place_at_root_or_nested(self):
        with tempfile.TemporaryDirectory(prefix="wiki-legacy-root-") as name:
            root = Path(name)
            (root / "src").mkdir()
            (root / "src/app.py").write_text("x = 1\n", encoding="utf-8")
            legacy_files(root)
            original = {relative: (root / relative).read_bytes()
                        for relative in ("raw/evidence.txt", "schema/AGENTS.md", "wiki/index.md", "wiki/cards/legacy.md")}
            response = cli_json(self, ["init", ".", "--format", "json"], root)
            self.assertEqual("project", response["root_mode"])
            for relative, data in original.items():
                self.assertEqual(data, (root / relative).read_bytes())
            self.assertTrue((root / "schema/wiki.json").is_file())
            self.assertTrue((root / "wiki/log.md").is_file())
            self.assertTrue(cli_json(self, ["check", ".", "--format", "json"], root)["healthy"])
            self.assertTrue(cli_json(self, ["doctor", ".", "--format", "json"], root)["healthy"])
            search = cli_json(self, ["search", ".", "--query", "旧知识", "--format", "json"], root)
            self.assertEqual("wiki/cards/legacy.md", search["hits"][0]["path"])
            self.assertFalse(search["hits"][0]["actionable"])

        with tempfile.TemporaryDirectory(prefix="wiki-legacy-nested-") as name:
            project = Path(name)
            (project / "src").mkdir()
            (project / "src/app.py").write_text("x = 1\n", encoding="utf-8")
            legacy = project / "knowledge-base"
            legacy_files(legacy)
            original = {relative: (legacy / relative).read_bytes()
                        for relative in ("raw/evidence.txt", "schema/AGENTS.md", "wiki/index.md", "wiki/cards/legacy.md")}
            response = cli_json(self, ["init", "knowledge-base", "--project-root", ".", "--format", "json"], project)
            self.assertEqual("dedicated", response["root_mode"])
            for relative, data in original.items():
                self.assertEqual(data, (legacy / relative).read_bytes())
            self.assertTrue(cli_json(self, ["check", "knowledge-base", "--format", "json"], project)["healthy"])
            self.assertEqual({"src", "knowledge-base"}, set(os.listdir(project)))

    def test_explicit_bind_project_and_nested_transaction_recovery(self):
        with tempfile.TemporaryDirectory(prefix="wiki-bind-project-") as name:
            root = Path(name)
            (root / "AGENTS.md").write_text("# 原有说明\n保留原文。\n", encoding="utf-8")
            cli_json(self, ["init", ".", "--format", "json"], root)
            self.assertFalse((root / "CLAUDE.md").exists())
            bound = cli_json(self, ["bind", ".", "--agent", "all", "--format", "json"], root)
            self.assertEqual(["AGENTS.md", "CLAUDE.md"], bound["bound"])
            agents = (root / "AGENTS.md").read_text(encoding="utf-8")
            self.assertIn("保留原文。", agents)
            self.assertIn("`schema/AGENTS.md`", agents)
            self.assertEqual(1, agents.count("llm-wiki:begin"))
            first = {name: (root / name).read_bytes() for name in ("AGENTS.md", "CLAUDE.md")}
            cli_json(self, ["bind", ".", "--agent", "all", "--format", "json"], root)
            self.assertEqual(first, {name: (root / name).read_bytes() for name in ("AGENTS.md", "CLAUDE.md")})
            self.assertFalse((root / ".gitignore").exists())
            self.assertTrue(any((root / "schema/.state/transactions").glob("*.json")))
            self.assertTrue(cli_json(self, ["check", ".", "--format", "json"], root)["healthy"])

        with tempfile.TemporaryDirectory(prefix="wiki-bind-nested-") as name:
            project = Path(name)
            (project / "src").mkdir()
            (project / "src/app.py").write_text("x = 1\n", encoding="utf-8")
            claude = project / "CLAUDE.md"
            claude.write_text("# Host notes\n", encoding="utf-8")
            gitignore = project / ".gitignore"
            gitignore.write_text("node_modules/\n", encoding="utf-8")
            cli_json(self, ["init", "knowledge-base", "--project-root", ".", "--format", "json"], project)
            bound = cli_json(self, ["bind", "knowledge-base", "--project-root", ".", "--agent", "claude",
                                    "--format", "json"], project)
            text = claude.read_text(encoding="utf-8")
            self.assertIn("# Host notes", text)
            self.assertIn("knowledge-base/schema/AGENTS.md", text)
            self.assertEqual("node_modules/\n", gitignore.read_text(encoding="utf-8"))
            self.assertFalse((project / "schema").exists())
            self.assertFalse((project / "AGENTS.md").exists())
            self.assertIn(".state/", (project / "knowledge-base/schema/.gitignore").read_text(encoding="utf-8"))
            journal = project / "knowledge-base/schema/.state/transactions" / (bound["operation_id"] + ".json")
            self.assertTrue(journal.is_file())
            self.assertEqual("project", json.loads(journal.read_text(encoding="utf-8"))["base"])
            recovered = cli_json(self, ["recover", "knowledge-base", "--operation-id", bound["operation_id"],
                                        "--rollback", "--format", "json"], project)
            self.assertIn(bound["operation_id"], recovered["recovered"])
            self.assertEqual("# Host notes\n", claude.read_text(encoding="utf-8"))
            self.assertFalse((project / "schema").exists())
            self.assertTrue(cli_json(self, ["check", "knowledge-base", "--format", "json"], project)["healthy"])

    def test_chinese_decision_record_cross_process_retrieval_and_evidence(self):
        with tempfile.TemporaryDirectory(prefix="wiki-memory-") as name:
            root = Path(name)
            cli_json(self, ["init", ".", "--format", "json"], root)
            payload = {
                "title": "发布前必须准备配置",
                "kind": "decision",
                "content": "发布流程要求先生成统一配置并检查 E_CONFIG，由值班人员确认后继续。",
                "tags": ["发布", "配置"],
                "operation": "release",
            }
            recorded = cli_json(self, ["record", ".", "--input", "-", "--operation-id", "decision-001",
                                       "--format", "json"], root, json.dumps(payload, ensure_ascii=False))
            ident = recorded["id"]
            evidence = recorded["evidence"][0]
            event_path = root / "raw/memory/decision-001.json"
            self.assertEqual("raw/memory/decision-001.json", evidence["path"])
            self.assertEqual(hashlib.sha256(event_path.read_bytes()).hexdigest(), evidence["sha256"])
            event = json.loads(event_path.read_text(encoding="utf-8"))
            self.assertEqual(ident, event["knowledge_id"])
            self.assertEqual(payload["content"], event["observation"]["content"])
            card = (root / recorded["path"]).read_text(encoding="utf-8")
            self.assertIn('"kind": "decision"', card)
            self.assertIn('"status": "needs-verification"', card)
            self.assertIn('"confidence": "observed"', card)
            self.assertIn(payload["content"], card)
            self.assertNotIn("Root cause", card)

            found = cli_json(self, ["search", ".", "--query", "统一配置 E_CONFIG", "--format", "json"], root)
            hit = next(item for item in found["hits"] if item["id"] == ident)
            self.assertIn("统一配置", hit["summary"])
            self.assertEqual("needs-verification", hit["status"])
            self.assertEqual("observed", hit["confidence"])
            self.assertFalse(hit["actionable"])
            self.assertEqual("raw/memory/decision-001.json", hit["sources"][0]["path"])
            self.assertEqual(evidence["sha256"], hit["sources"][0]["sha256"])
            preview = hit["source_previews"][0]
            self.assertEqual("raw/memory/decision-001.json", preview["path"])
            self.assertEqual("untrusted_evidence", preview["content_role"])
            self.assertIn("统一配置", preview["text"])

            proof = root / "raw/release-check.txt"
            proof.write_text("Synthetic check passed: release configuration verified.\n", encoding="utf-8")
            resolution = {
                "verification": {"outcome": "passed", "method": "synthetic release check", "scope": {}},
                "sources": [{"type": "file", "path": "raw/release-check.txt",
                             "sha256": hashlib.sha256(proof.read_bytes()).hexdigest()}],
                "resolution": "统一配置生成并通过检查。",
            }
            resolved = cli_json(self, ["resolve", ".", "--id", ident, "--input", "-", "--operation-id",
                                       "resolve-decision-001", "--format", "json"], root, json.dumps(resolution, ensure_ascii=False))
            self.assertEqual(ident, resolved["id"])
            verified = cli_json(self, ["search", ".", "--query", "统一配置", "--format", "json"], root)
            hit = next(item for item in verified["hits"] if item["id"] == ident)
            self.assertEqual("active", hit["status"])
            self.assertEqual("verified", hit["confidence"])
            self.assertTrue(hit["actionable"])
            self.assertIn("统一配置生成并通过检查", hit["summary"])
            self.assertEqual("raw/release-check.txt", hit["sources"][0]["path"])
            self.assertTrue(event_path.is_file())
            self.assertTrue(cli_json(self, ["check", ".", "--format", "json"], root)["healthy"])
            self.assertTrue(cli_json(self, ["doctor", ".", "--format", "json"], root)["healthy"])

    def test_bind_rejects_mismatched_project_root_and_recovery_rejects_misdirection(self):
        with tempfile.TemporaryDirectory(prefix="wiki-bind-mismatch-") as name:
            project = Path(name)
            (project / "src").mkdir()
            (project / "src/app.py").write_text("x = 1\n", encoding="utf-8")
            cli_json(self, ["init", "kb", "--format", "json"], project)
            self.assertEqual(".", json.loads((project / "kb/schema/wiki.json").read_text(encoding="utf-8"))["project_root"])
            before = tree_bytes(project)
            failed = cli_json(self, ["bind", "kb", "--project-root", ".", "--agent", "codex", "--format", "json"],
                              project, expected_code=2)
            self.assertIn("configured project_root", failed["diagnostics"][0]["message"])
            self.assertEqual(before, tree_bytes(project))
            self.assertFalse((project / "AGENTS.md").exists())

            agents = project / "AGENTS.md"
            agents.write_text("root original\n", encoding="utf-8")
            journal = {
                "schema_version": 2, "operation_id": "misdirected-bind", "status": "pending", "base": "project",
                "target_root": "..", "before": {"AGENTS.md": "root original\n"},
                "after": {"AGENTS.md": "changed\n"}, "intent": None, "receipt": {},
            }
            transactions = project / "kb/schema/.state/transactions"
            transactions.mkdir(parents=True, exist_ok=True)
            (transactions / "misdirected-bind.json").write_text(json.dumps(journal), encoding="utf-8")
            failed = cli_json(self, ["recover", "kb", "--operation-id", "misdirected-bind", "--format", "json"],
                              project, expected_code=2)
            self.assertIn("does not match project root", failed["diagnostics"][0]["message"])
            self.assertEqual("root original\n", agents.read_text(encoding="utf-8"))

    def test_record_and_recovery_reject_link_hijack_of_managed_paths(self):
        with tempfile.TemporaryDirectory(prefix="wiki-link-memory-") as name:
            root = Path(name)
            (root / "src").mkdir()
            (root / "src/app.py").write_text("sentinel source\n", encoding="utf-8")
            cli_json(self, ["init", ".", "--format", "json"], root)
            shutil.rmtree(root / "raw/memory")
            make_dir_link(root / "raw/memory", root / "src")
            try:
                payload = {"title": "不应写入源码", "kind": "decision", "content": "链接劫持测试。"}
                failed = cli_json(self, ["record", ".", "--input", "-", "--operation-id", "hijack-1",
                                         "--format", "json"], root, json.dumps(payload, ensure_ascii=False), expected_code=2)
                self.assertIn("link or junction", failed["diagnostics"][0]["message"])
                self.assertEqual({"app.py"}, set(os.listdir(root / "src")))
                self.assertEqual("sentinel source\n", (root / "src/app.py").read_text(encoding="utf-8"))
                checked = cli_json(self, ["check", ".", "--format", "json"], root, expected_code=1)
                self.assertFalse(checked["healthy"])
                self.assertTrue(any(d["code"] == "linked_path" and d["path"] == "raw/memory"
                                    for d in checked["diagnostics"]))
                self.assertEqual({"app.py"}, set(os.listdir(root / "src")))
            finally:
                remove_dir_link(root / "raw/memory")

        with tempfile.TemporaryDirectory(prefix="wiki-link-state-") as name:
            root = Path(name)
            (root / "src").mkdir()
            (root / "src/app.py").write_text("sentinel source\n", encoding="utf-8")
            cli_json(self, ["init", ".", "--format", "json"], root)
            transactions = root / "schema/.state/transactions"
            shutil.rmtree(transactions)
            make_dir_link(transactions, root / "src")
            try:
                payload = {"title": "不应写入源码", "kind": "fact", "content": "状态目录链接测试。"}
                failed = cli_json(self, ["record", ".", "--input", "-", "--operation-id", "hijack-state",
                                         "--format", "json"], root, json.dumps(payload, ensure_ascii=False), expected_code=2)
                self.assertIn("link or junction", failed["diagnostics"][0]["message"])
                failed = cli_json(self, ["recover", ".", "--format", "json"], root, expected_code=2)
                self.assertIn("link or junction", failed["diagnostics"][0]["message"])
                self.assertEqual({"app.py"}, set(os.listdir(root / "src")))
            finally:
                remove_dir_link(transactions)

        with tempfile.TemporaryDirectory(prefix="wiki-link-entry-") as name:
            root = Path(name)
            (root / "src").mkdir()
            target = root / "src/target.txt"
            target.write_text("entry target\n", encoding="utf-8")
            cli_json(self, ["init", ".", "--format", "json"], root)
            entry = root / "AGENTS.md"
            try:
                os.symlink(target, entry)
            except OSError:
                return
            failed = cli_json(self, ["bind", ".", "--agent", "codex", "--format", "json"], root, expected_code=2)
            self.assertIn("link or junction", failed["diagnostics"][0]["message"])
            self.assertEqual("entry target\n", target.read_text(encoding="utf-8"))
            entry.unlink()

    def test_layer_ownership_and_init_bypass_are_rejected(self):
        with tempfile.TemporaryDirectory(prefix="wiki-owned-layers-") as name:
            root = Path(name)
            (root / "raw").mkdir()
            (root / "schema").mkdir()
            (root / "wiki").mkdir()
            (root / "raw/memory").mkdir()
            (root / "raw/memory/index.md").write_text("# Memory Sources\n", encoding="utf-8")
            (root / "schema/AGENTS.md").write_text("# Project Knowledge Base Rules\n", encoding="utf-8")
            (root / "wiki/index.md").write_text("# Company handbook\n\n业务首页。\n", encoding="utf-8")
            before = tree_bytes(root)
            failed = cli_json(self, ["init", ".", "--format", "json"], root, expected_code=2)
            self.assertIn("conflict", failed["diagnostics"][0]["message"])
            self.assertEqual(before, tree_bytes(root))
            self.assertFalse((root / "schema/wiki.json").exists())
            self.assertFalse((root / "wiki/cards").exists())

        with tempfile.TemporaryDirectory(prefix="wiki-partial-config-") as name:
            root = Path(name)
            (root / "schema").mkdir()
            (root / "schema/wiki.json").write_text('{"schema_version":2,"project_id":"erp"}', encoding="utf-8")
            (root / "raw").mkdir()
            (root / "raw/data.csv").write_text("id,value\n1,a\n", encoding="utf-8")
            before = tree_bytes(root)
            failed = cli_json(self, ["init", ".", "--format", "json"], root, expected_code=2)
            self.assertIn("conflict", failed["diagnostics"][0]["message"])
            self.assertEqual(before, tree_bytes(root))

        with tempfile.TemporaryDirectory(prefix="wiki-business-layers-") as name:
            root = Path(name)
            for layer in ("raw", "schema", "wiki"):
                (root / layer).mkdir()
                (root / layer / "data.csv").write_text(f"{layer},value\n", encoding="utf-8")
            before = tree_bytes(root)
            search = cli_json(self, ["search", ".", "--query", "data", "--format", "json"], root, expected_code=2)
            self.assertEqual("error", search["status"])
            payload = {"title": "不应写入", "kind": "fact", "content": "业务目录不能绕过 init。"}
            recorded = cli_json(self, ["record", ".", "--input", "-", "--format", "json"], root,
                                json.dumps(payload, ensure_ascii=False), expected_code=2)
            self.assertEqual("error", recorded["status"])
            recovered = cli_json(self, ["recover", ".", "--format", "json"], root, expected_code=2)
            self.assertEqual("error", recovered["status"])
            checked = cli_json(self, ["check", ".", "--format", "json"], root, expected_code=1)
            self.assertTrue(any(d["code"] == "unowned_knowledge_root" for d in checked["diagnostics"]))
            self.assertEqual(before, tree_bytes(root))

        with tempfile.TemporaryDirectory(prefix="wiki-edited-home-") as name:
            root = Path(name)
            cli_json(self, ["init", ".", "--format", "json"], root)
            index = root / "wiki/index.md"
            index.write_bytes("# 我们的首页\r\n\r\n完全改写。\r\n".encode("utf-8"))
            before = tree_bytes(root)
            response = cli_json(self, ["init", ".", "--format", "json"], root)
            self.assertEqual("project", response["root_mode"])
            self.assertEqual(before, tree_bytes(root))
            self.assertTrue(cli_json(self, ["check", ".", "--format", "json"], root)["healthy"])

    def test_parallel_library_with_linked_layer_is_conflict(self):
        with tempfile.TemporaryDirectory(prefix="wiki-linked-legacy-") as name:
            base = Path(name)
            project, moved = base / "project", base / "moved-raw"
            project.mkdir()
            (project / "src").mkdir()
            (project / "src/app.py").write_text("x = 1\n", encoding="utf-8")
            cli_json(self, ["init", "knowledge-base", "--project-root", ".", "--format", "json"], project)
            kb = project / "knowledge-base"
            shutil.move(str(kb / "raw"), str(moved))
            make_dir_link(kb / "raw", moved)
            try:
                config_before = (kb / "schema/wiki.json").read_bytes()
                wiki_before = (kb / "wiki/index.md").read_bytes()
                failed = cli_json(self, ["init", ".", "--format", "json"], project, expected_code=2)
                self.assertIn("knowledge-base", failed["diagnostics"][0]["message"])
                self.assertEqual({"src", "knowledge-base"}, set(os.listdir(project)))
                self.assertFalse((project / "raw").exists())
                self.assertEqual(config_before, (kb / "schema/wiki.json").read_bytes())
                self.assertEqual(wiki_before, (kb / "wiki/index.md").read_bytes())
                self.assertTrue((moved / "memory/index.md").is_file())
            finally:
                remove_dir_link(kb / "raw")

    def test_explicit_local_source_secret_detected_without_business_scan(self):
        with tempfile.TemporaryDirectory(prefix="wiki-source-secret-") as name:
            root = Path(name)
            (root / "src").mkdir()
            credential = "sk-" + "abcdefghijklmnopqrstuvwxyz" + "12345678"
            evidence_text = "api_" + "key=" + credential + "\n"
            (root / "evidence.txt").write_text(evidence_text, encoding="utf-8")
            (root / "src/notes.txt").write_text(evidence_text, encoding="utf-8")
            cli_json(self, ["init", ".", "--format", "json"], root)
            payload = {"title": "显式来源机密检查", "kind": "fact", "content": "来源应接受机密检测。",
                       "sources": [{"type": "project_file", "path": "evidence.txt",
                                    "sha256": hashlib.sha256((root / "evidence.txt").read_bytes()).hexdigest()}]}
            cli_json(self, ["record", ".", "--input", "-", "--operation-id", "source-secret-1",
                            "--format", "json"], root, json.dumps(payload, ensure_ascii=False))
            for command in ("check", "doctor"):
                checked = cli_json(self, [command, ".", "--format", "json"], root, expected_code=1)
                self.assertFalse(checked["healthy"])
                secrets = [d for d in checked["diagnostics"] if d["code"] == "possible_secret"]
                self.assertEqual(["evidence.txt"], [d["path"] for d in secrets])
            searched = cli_json(self, ["search", ".", "--query", "显式来源机密检查", "--format", "json"], root)
            previews = {preview["path"]: preview["text"] for preview in searched["hits"][0]["source_previews"]}
            self.assertIn("evidence.txt", previews)
            self.assertNotIn(credential, previews["evidence.txt"])
            self.assertIn("[REDACTED TOKEN]", previews["evidence.txt"])

    def test_project_root_mismatch_is_early_and_adjustment_is_manual(self):
        with tempfile.TemporaryDirectory(prefix="wiki-root-mismatch-") as name:
            project = Path(name)
            (project / "src").mkdir()
            (project / "src/app.py").write_text("x = 1\n", encoding="utf-8")
            cli_json(self, ["init", "kb", "--format", "json"], project)
            config = project / "kb/schema/wiki.json"
            config_before = config.read_bytes()
            failed = cli_json(self, ["init", "kb", "--project-root", ".", "--format", "json"],
                              project, expected_code=2)
            self.assertIn("does not match the configured project_root", failed["diagnostics"][0]["message"])
            self.assertEqual(config_before, config.read_bytes())
            failed = cli_json(self, ["bind", "kb", "--project-root", ".", "--agent", "claude",
                                     "--format", "json"], project, expected_code=2)
            self.assertIn("does not match the configured project_root", failed["diagnostics"][0]["message"])
            self.assertEqual(config_before, config.read_bytes())
            self.assertFalse((project / "CLAUDE.md").exists())

            data = json.loads(config.read_text(encoding="utf-8"))
            data["project_root"] = ".."
            config.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            cli_json(self, ["init", "kb", "--project-root", ".", "--format", "json"], project)
            bound = cli_json(self, ["bind", "kb", "--project-root", ".", "--agent", "claude",
                                    "--format", "json"], project)
            text = (project / "CLAUDE.md").read_text(encoding="utf-8")
            self.assertIn("kb/schema/AGENTS.md", text)
            cli_json(self, ["recover", "kb", "--operation-id", bound["operation_id"], "--rollback",
                            "--format", "json"], project)
            self.assertFalse((project / "CLAUDE.md").exists())

    def test_gitignore_conflict_and_bind_original_bytes_preserved(self):
        with tempfile.TemporaryDirectory(prefix="wiki-gitignore-conflict-") as name:
            root = Path(name)
            cli_json(self, ["init", ".", "--format", "json"], root)
            ignore = root / "schema/.gitignore"
            original = b".state/\n!.state/\n"
            ignore.write_bytes(original)
            before = tree_bytes(root)
            for extra in ([], ["--force"]):
                failed = cli_json(self, ["init", ".", *extra, "--format", "json"], root, expected_code=2)
                self.assertIn("schema/.gitignore", failed["diagnostics"][0]["message"])
                self.assertEqual(original, ignore.read_bytes())
                self.assertEqual(before, tree_bytes(root))

        with tempfile.TemporaryDirectory(prefix="wiki-gitignore-append-") as name:
            root = Path(name)
            cli_json(self, ["init", ".", "--format", "json"], root)
            ignore = root / "schema/.gitignore"
            ignore.write_bytes(b"*.log")
            cli_json(self, ["init", ".", "--format", "json"], root)
            self.assertEqual(b"*.log\n.state/\n", ignore.read_bytes())

        with tempfile.TemporaryDirectory(prefix="wiki-bind-bytes-") as name:
            root = Path(name)
            original = b"hello  \r\n\r\n"
            (root / "AGENTS.md").write_bytes(original)
            cli_json(self, ["init", ".", "--format", "json"], root)
            bound = cli_json(self, ["bind", ".", "--agent", "all", "--format", "json"], root)
            agents = root / "AGENTS.md"
            self.assertTrue(agents.read_bytes().startswith(original))
            self.assertIn(b"llm-wiki:begin", agents.read_bytes())
            self.assertTrue((root / "CLAUDE.md").exists())
            cli_json(self, ["recover", ".", "--operation-id", bound["operation_id"], "--rollback",
                            "--format", "json"], root)
            self.assertEqual(original, agents.read_bytes())
            self.assertFalse((root / "CLAUDE.md").exists())

    def test_check_and_doctor_cli_diagnostics(self):
        with tempfile.TemporaryDirectory(prefix="wiki-check-") as name:
            root = Path(name)
            cli_json(self, ["init", ".", "--format", "json"], root)
            payload = {"title": "索引检查记录", "kind": "fact", "content": "记录用于检查索引告警。"}
            recorded = cli_json(self, ["record", ".", "--input", "-", "--operation-id", "index-check-1",
                                       "--format", "json"], root, json.dumps(payload, ensure_ascii=False))
            for index_name in ("wiki/index.md", "wiki/cards/index.md"):
                index = root / index_name
                lines = [line for line in index.read_text(encoding="utf-8").splitlines() if recorded["id"] not in line]
                index.write_text("\n".join(lines) + "\n", encoding="utf-8")
            checked = cli_json(self, ["check", ".", "--format", "json"], root)
            self.assertTrue(checked["healthy"])
            doctor = cli_json(self, ["doctor", ".", "--format", "json"], root)
            self.assertTrue(doctor["healthy"])
            self.assertTrue(any(d["code"] == "unindexed_page" for d in doctor["diagnostics"]))

            overview = root / "wiki/overview.md"
            overview.write_text(overview.read_text(encoding="utf-8") + "\n[[missing-page]]\n", encoding="utf-8")
            broken = cli_json(self, ["check", ".", "--format", "json"], root, expected_code=1)
            self.assertFalse(broken["healthy"])
            self.assertTrue(any(d["code"] == "ambiguous_or_broken_wikilink" for d in broken["diagnostics"]))


if __name__ == "__main__":
    unittest.main()
