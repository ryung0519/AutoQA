import asyncio
import json
import os
from pathlib import Path
import sys

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


@pytest.mark.asyncio
async def test_stdio_workflow_and_review_gate(tmp_path):
    """Actual MCP subprocess: isolated workspace, no browser/API/network required."""
    from autoqa.core.models import FeatureTree, FeatureNode
    from autoqa.storage.feature_tree_store import save_feature_tree

    url = "https://example.test"
    (tmp_path / "config.yaml").write_text(
        f"target_url: {url}\nprovider: mock\napi_key: secret-not-for-tools\n", encoding="utf-8"
    )
    tree = FeatureTree(target_url=url, root_nodes=[FeatureNode(name="목록")])
    save_feature_tree(tree, tmp_path / "feature_trees")
    env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1]))
    params = StdioServerParameters(command=sys.executable, args=[
        "-m", "autoqa.mcp_server", "--workspace", str(tmp_path)
    ], env=env)
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            listed = await session.list_tools()
            assert len(listed.tools) == 8

            async def call(name, args=None):
                return await session.call_tool(name, args or {})

            status = await call("get_status")
            assert "secret-not-for-tools" not in str(status)
            assert str(tmp_path) in status.content[0].text.replace("\\\\", "\\")
            assert (await call("generate_test_cases")).isError
            assert (await call("review_features", {"approved": True, "deleted_ids": ["bad"]})).isError
            assert not (await call("review_features", {"approved": True})).isError
            job = json.loads((await call("generate_test_cases")).content[0].text)
            for _ in range(100):
                progress = json.loads((await call("get_job", {"job_id": job["job_id"]})).content[0].text)
                if progress["status"] != "running":
                    break
                await asyncio.sleep(.05)
            assert progress["status"] == "completed", progress
            cases = json.loads((await call("get_test_cases")).content[0].text)
            assert cases["target_url"] == url
            assert cases["cases"]
            assert (await call("run_tests", {"case_ids": ["unknown"]})).isError
            assert not (await call("review_features", {"approved": False})).isError
            assert not (tmp_path / "outputs/mcp_test_cases.json").exists()
            assert (await call("run_tests", {"case_ids": ["TC_001-001"]})).isError
