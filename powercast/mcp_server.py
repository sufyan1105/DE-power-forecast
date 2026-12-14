"""MCP server exposing the analyst tools, for Claude Desktop, Cursor or any MCP client.

    uv run python -m powercast.mcp_server     # stdio transport
"""
from mcp.server.mcpserver import MCPServer

from powercast import tools

mcp = MCPServer("de-power", instructions=tools.SCHEMA_DOC)
for fn in tools.TOOLS.values():
    mcp.tool()(fn)

if __name__ == "__main__":
    mcp.run()
