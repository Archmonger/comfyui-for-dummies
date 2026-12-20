"""ComfyUI For Dummies — a ChatGPT-style assistant that builds and runs ComfyUI workflows for you."""
from __future__ import annotations

WEB_DIRECTORY = "./web_ext"
NODE_CLASS_MAPPINGS: dict = {}
NODE_DISPLAY_NAME_MAPPINGS: dict = {}
__all__ = ["NODE_CLASS_MAPPINGS", "NODE_DISPLAY_NAME_MAPPINGS", "WEB_DIRECTORY"]

try:
    from server import PromptServer  # type: ignore

    from .dummies import routes as _routes

    _routes.register(PromptServer.instance.routes)
    print("[ComfyUI-For-Dummies] chat UI available at /dummies/")
except ImportError:
    # Imported outside ComfyUI (e.g. by tests): nothing to register.
    pass
