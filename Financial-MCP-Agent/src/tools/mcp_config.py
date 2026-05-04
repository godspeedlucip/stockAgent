"""MCP server configuration for Financial-MCP-Agent."""

import os
import sys
from pathlib import Path

MCP_SERVER_URL = os.getenv("MCP_SERVER_URL", "").strip()

if MCP_SERVER_URL:
    SERVER_CONFIGS = {
        "a_share_mcp_v2": {
            "url": MCP_SERVER_URL,
            "transport": "sse",
        }
    }
else:
    _DEFAULT_MCP_SERVER_SCRIPT = (
        Path(__file__).resolve().parents[3] / "a-share-mcp-is-just-i-need" / "mcp_server.py"
    )
    MCP_SERVER_SCRIPT = os.getenv("MCP_SERVER_SCRIPT", str(_DEFAULT_MCP_SERVER_SCRIPT))
    MCP_PYTHON = os.getenv("MCP_PYTHON", sys.executable)

    SERVER_CONFIGS = {
        "a_share_mcp_v2": {
            "command": MCP_PYTHON,
            "args": [MCP_SERVER_SCRIPT],
            "transport": "stdio",
        }
    }
