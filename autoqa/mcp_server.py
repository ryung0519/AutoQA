"""Local stdio MCP entry point. No terminal input is read by tools."""
from __future__ import annotations

import argparse
import asyncio
from contextlib import asynccontextmanager
from dataclasses import asdict
import json
import os
from pathlib import Path
import uuid

from mcp.server.fastmcp import FastMCP


def create_server(config_path: str | Path | None = None) -> FastMCP:
    # Imported after main selects AUTOQA_WORKSPACE.
    from autoqa.ai_providers.factory import create_ai_client
    from autoqa.config_loader import load_config, build_sessions, ExplorationStart
    from autoqa.core.models import TestCase
    from autoqa.modules.tree_explorer import TreeExplorer
    from autoqa.modules.tc_generator import TCGenerator
    from autoqa.modules.cross_session_runner import CrossSessionRunner
    from autoqa.modules.excel_reporter import ExcelReporter, export_feature_list_excel
    from autoqa.storage.feature_tree_store import (
        save_feature_tree, load_feature_tree, _node_to_dict,
    )
    from autoqa.storage.exploration_start_store import load_first_action
    from autoqa.paths import WORKSPACE
    from autoqa.utils.doc_reader import scan_directory

    config = load_config(config_path)
    jobs: dict[str, dict] = {}
    tasks: set[asyncio.Task] = set()

    @asynccontextmanager
    async def lifespan(server):
        try:
            yield {}
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    server = FastMCP("AutoQA Tree", lifespan=lifespan, instructions=(
        "Explore, show the feature tree to the user, apply their review, generate cases, "
        "then execute the reviewed cases. Long operations return a job_id; poll get_job. "
        "Execution clicks and submits forms on the configured site. Internal AI uses "
        "the locally configured provider/API key, not the host model."
    ))

    def client():
        return create_ai_client(
            provider=config.provider, api_key=config.api_key, model=config.model,
            reference_content=scan_directory(str(WORKSPACE / "input/document")),
            form_content=scan_directory(str(WORKSPACE / "input/form")),
        )

    def idle():
        if tasks:
            raise ValueError("A job is already running. Wait for it before changing the workflow.")

    def ensure_reviewed(tree):
        if not tree.is_reviewed_by_human:
            raise ValueError("Review the feature tree before generating or executing cases.")

    def artifact(name):
        path = WORKSPACE / "outputs" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        return path

    def write_json(name, value):
        path = artifact(name)
        path.write_text(json.dumps(value, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        return str(path)

    def start(operation):
        idle()
        job_id = uuid.uuid4().hex
        jobs[job_id] = {"job_id": job_id, "status": "running"}

        async def run():
            try:
                jobs[job_id].update(status="completed", result=await operation())
            except asyncio.CancelledError:
                jobs[job_id].update(status="cancelled")
                raise
            except Exception as exc:
                # Provider exceptions can contain request data or credentials.
                jobs[job_id].update(status="failed", error_type=type(exc).__name__)

        task = asyncio.create_task(run())
        tasks.add(task)
        task.add_done_callback(tasks.discard)
        return dict(jobs[job_id])

    @server.tool()
    def get_status() -> dict:
        """Get workspace, configured site and provider without revealing credentials."""
        return {"workspace": str(WORKSPACE), "target_url": config.target_url,
                "provider": config.provider, "mock": config.provider == "mock",
                "running_jobs": len(tasks)}

    @server.tool()
    def get_job(job_id: str) -> dict:
        """Read a background job's status/result. Job IDs last until server shutdown."""
        if job_id not in jobs:
            raise ValueError("Unknown job ID (possibly from a previous server session).")
        return jobs[job_id]

    @server.tool()
    async def explore_site(first_click: str = "") -> dict:
        """Start exploration of the configured site, saving an UNREVIEWED feature tree.

        first_click optionally names the exact menu to click after login. Manual
        terminal recording is unavailable over stdio; saved first clicks are reused.
        """
        initial = config.exploration_start
        if first_click.strip():
            initial = ExplorationStart(mode="click", target=first_click.strip())
        elif not initial.target:
            initial = load_first_action(config.target_url) or initial
        if initial.mode == "manual":
            raise ValueError("Use first_click or record with 1_main.py before using MCP.")

        async def operation():
            sessions = build_sessions(config) or []
            session = next((s for s in sessions if s.name == "user"), sessions[0] if sessions else None)
            tree = await TreeExplorer(client(), headless=not config.show_browser,
                                      session=session, exploration_start=initial).explore(config.target_url)
            tree.is_reviewed_by_human = False
            path = save_feature_tree(tree)
            export_feature_list_excel(tree, str(artifact("feature_list.xlsx")))
            # Old cases must never be executed against a newly explored tree.
            artifact("mcp_test_cases.json").unlink(missing_ok=True)
            return {"tree_path": str(path), "next": "get_feature_tree then review_features"}
        return start(operation)

    @server.tool()
    def get_feature_tree() -> dict:
        """Read the saved feature tree to present it for user review."""
        tree = load_feature_tree(config.target_url)
        return {"target_url": tree.target_url, "reviewed": tree.is_reviewed_by_human,
                "root_nodes": [_node_to_dict(n) for n in tree.root_nodes]}

    @server.tool()
    def review_features(approved: bool, deleted_ids: list[str] | None = None,
                        renamed: dict[str, str] | None = None) -> dict:
        """Apply the user's review. Set approved only after the user has reviewed the tree."""
        idle()
        tree = load_feature_tree(config.target_url)
        nodes = {n.id: n for root in tree.root_nodes for n in root.flatten()}
        ids = set(deleted_ids or []) | set(renamed or {})
        if ids - nodes.keys():
            raise ValueError("Unknown feature IDs.")
        if any(not name.strip() for name in (renamed or {}).values()):
            raise ValueError("Feature names must not be empty.")
        for key in deleted_ids or []:
            nodes[key].mark_deleted()
        for key, name in (renamed or {}).items():
            nodes[key].rename(name)
        tree.is_reviewed_by_human = approved
        save_feature_tree(tree)
        export_feature_list_excel(tree, str(artifact("feature_list.xlsx")))
        artifact("mcp_test_cases.json").unlink(missing_ok=True)
        return {"reviewed": approved, "features": len(tree.all_active_leaf_features())}

    @server.tool()
    async def generate_test_cases() -> dict:
        """Generate cases for a reviewed tree, without executing browser actions."""
        tree = load_feature_tree(config.target_url)
        ensure_reviewed(tree)

        async def operation():
            cases = await TCGenerator(client()).generate_for_tree(tree)
            data = {"target_url": config.target_url, "cases": [asdict(tc) for tc in cases]}
            return {"path": write_json("mcp_test_cases.json", data), "count": len(cases)}
        return start(operation)

    @server.tool()
    def get_test_cases() -> dict:
        """Read generated cases before deciding which ones to run."""
        return json.loads(artifact("mcp_test_cases.json").read_text(encoding="utf-8"))

    @server.tool()
    async def run_tests(case_ids: list[str]) -> dict:
        """Execute explicitly selected TC IDs on the configured site and create Excel.

        This can submit forms and change site data. Present the cases to the user
        before execution. Discovered/additional cases are reported, not auto-executed.
        BLOCKED cases remain blocked; no simulated human actions are recorded.
        """
        tree = load_feature_tree(config.target_url)
        ensure_reviewed(tree)
        data = get_test_cases()
        if data["target_url"] != config.target_url:
            raise ValueError("Generate cases for the configured site first.")
        by_id = {tc["tc_id"]: tc for tc in data["cases"]}
        if not case_ids or set(case_ids) - by_id.keys():
            raise ValueError("Provide a nonempty list of existing TC IDs.")
        cases = [TestCase(**by_id[key]) for key in dict.fromkeys(case_ids)]

        async def operation():
            results, discovered, additional = await CrossSessionRunner(
                client(), headless=not config.show_browser
            ).run_with_discovery(config.target_url, cases, sessions=build_sessions(config),
                                 known_feature_names={n.name for n in tree.all_active_leaf_features()})
            report = ExcelReporter().build_with_tc_sheet(cases, results, str(artifact("autoqa_report.xlsx")))
            path = write_json("mcp_results.json", {
                "results": [asdict(r) for r in results],
                "discovered_features": [asdict(n) for n in discovered],
                "additional_cases": [asdict(tc) for tc in additional],
            })
            return {"report": str(report), "results_path": path,
                    "counts": {status: sum(r.status.value == status for r in results)
                               for status in ("P", "F", "BLOCKED", "NOT_RUN")}}
        return start(operation)

    return server


def main():
    parser = argparse.ArgumentParser(description="AutoQA Tree stdio MCP server")
    parser.add_argument("--workspace", required=True, type=Path, help="Directory for config, input and outputs")
    parser.add_argument("--config", type=Path, help="Config file (default: workspace/config.yaml)")
    args = parser.parse_args()
    workspace = args.workspace.expanduser().resolve()
    workspace.mkdir(parents=True, exist_ok=True)
    config_path = args.config.resolve() if args.config else workspace / "config.yaml"
    if not config_path.is_file():
        parser.error(f"Config file does not exist: {config_path}")
    os.environ["AUTOQA_WORKSPACE"] = str(workspace)
    os.chdir(workspace)
    create_server(config_path).run(transport="stdio")


if __name__ == "__main__":
    main()
