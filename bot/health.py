from __future__ import annotations

import logging

from aiohttp import web

from bot.storage import Storage

logger = logging.getLogger(__name__)


async def start_health_server(port: int, storage: Storage) -> web.AppRunner:
    """Start a lightweight HTTP health-check server on 0.0.0.0:<port> for Render."""

    async def handle_health(_request: web.Request) -> web.Response:
        try:
            ok = await storage.ping()
        except Exception:
            logger.exception("Health check storage ping failed")
            return web.json_response(
                {"status": "degraded", "storage": storage.backend_name},
                status=503,
            )
        if not ok:
            return web.json_response(
                {"status": "degraded", "storage": storage.backend_name},
                status=503,
            )
        return web.json_response({"status": "ok", "storage": storage.backend_name})

    app = web.Application()
    app.router.add_get("/", handle_health)
    app.router.add_get("/health", handle_health)

    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, host="0.0.0.0", port=port)
    await site.start()
    logger.info("Health-check HTTP server listening on 0.0.0.0:%s", port)
    return runner
