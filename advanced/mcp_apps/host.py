"""Minimal local MCP Apps host for the assignment demo."""

from pathlib import Path

from mcp import Client
from starlette.applications import Starlette
from starlette.responses import FileResponse, HTMLResponse, JSONResponse
from starlette.routing import Route

from .server import UI_URI, create_server

server = create_server()


async def home(request):
    return FileResponse(Path(__file__).with_name("host.html"))


async def ui(request):
    async with Client(server) as client:
        resource = (await client.read_resource(UI_URI)).contents[0]
    return HTMLResponse(resource.text)


async def call(request):
    if request.headers.get("origin") != str(request.base_url).rstrip("/"):
        return JSONResponse({"error": "Chỉ chấp nhận yêu cầu từ host demo."}, status_code=403)
    try:
        data = await request.json()
        name, arguments = data["name"], data.get("arguments", {})
        if name not in ("list_cases", "review_case", "flag_case") or not isinstance(
            arguments, dict
        ):
            raise ValueError
    except (KeyError, TypeError, ValueError):
        return JSONResponse({"error": "Yêu cầu không hợp lệ."}, status_code=400)
    async with Client(server) as client:
        result = await client.call_tool(name, arguments)
    return JSONResponse(result.model_dump(mode="json", by_alias=True, exclude_none=True))


app = Starlette(
    routes=[
        Route("/", home),
        Route("/ui", ui),
        Route("/call", call, methods=["POST"]),
    ]
)
