import asyncio
import json
import sys
import time
from contextlib import asynccontextmanager
from pathlib import Path

from .tracing import trace


@asynccontextmanager
async def local_client(database_path, user_id, sport="", confirmed_tool=""):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    project = str(Path(__file__).resolve().parents[2])
    params = StdioServerParameters(
        command=sys.executable, args=["-m", "backend.app.mcp_server"], cwd=project,
        env={"SPORT_AGENT_DB": database_path, "PYTHONPATH": project, "SPORT_AGENT_OWNER": user_id,
             "SPORT_AGENT_SPORT": sport, "SPORT_AGENT_CONFIRMED_TOOL": confirmed_tool},
    )
    async with stdio_client(params) as (reader, writer):
        async with ClientSession(reader, writer) as client:
            await client.initialize()
            yield client


async def tool_result(client, name, arguments):
    result = await client.call_tool(name, arguments)
    if result.isError:
        raise RuntimeError(f"MCP tool failed: {name}")
    if result.structuredContent is not None:
        return result.structuredContent
    content = next((item.text for item in result.content if item.type == "text"), None)
    if content is None:
        raise RuntimeError(f"MCP tool returned no JSON: {name}")
    return json.loads(content)


async def read_context(database_path, user_id="legacy", sport="", steps=None, parent=None):
    async def read():
        async with local_client(database_path, user_id, sport) as client:
            values = {}
            for field, name in (("profile", "get_profile"), ("sessions", "get_training_history"),
                                ("active_plan", "get_current_plan")):
                started = time.perf_counter()
                status, output = "ok", {}
                try:
                    value = await tool_result(client, name, {})
                    values[field] = value["sessions"] if field == "sessions" else value
                    output = {"records": len(values[field])} if field == "sessions" else {"available": bool(value)}
                except (Exception, asyncio.CancelledError) as error:
                    status, output = "error", {"error_type": type(error).__name__}
                    raise
                finally:
                    if steps is not None:
                        steps.append(trace("mcp_tool", started, name, status=status, parent_span_id=parent,
                                           input={"tool": name, "arguments": {}, "transport": "mcp/stdio"}, output=output))
            values["active_plan"] = values["active_plan"] or None
            return values

    return await asyncio.wait_for(read(), timeout=25)


async def call_local_tool(database_path, user_id, sport, name, arguments, *, confirmed_tool=""):
    async def call():
        async with local_client(database_path, user_id, sport, confirmed_tool) as client:
            return await tool_result(client, name, arguments)

    return await asyncio.wait_for(call(), timeout=25)


async def execute_confirmed_record(database_path, user_id, run_id, values):
    name = "record_training_session"
    return await call_local_tool(database_path, user_id, "", name, {"run_id": run_id, **values}, confirmed_tool=name)
