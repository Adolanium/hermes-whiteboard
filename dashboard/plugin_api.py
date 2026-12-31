"""Backend for the Whiteboard page in Hermes Desktop, mounted at ``/api/plugins/whiteboard/``.

The page writes a copy of each board here while chat access is on, so the agent's whiteboard_*
tools can read it, and it collects what the agent sent (new boards, proposed changes) from the
inbox. Files live under ``<hermes home>/plugin-data/whiteboard/`` (see store.py).

Markdown export also comes through here: the page shows the system save dialog, then asks this
backend to write the one file the person named (see picked.py).

Send to Kanban comes through here too: on a click, the page asks this backend to make cards
in Hermes Kanban, or to read one Kanban board so it can be laid out as a whiteboard (see kanban.py).

A linked board follows its chat through here as well: the page says which chat each board is linked
to (ids only), and reads back what the hooks saw in those chats (see follow.py).
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

from fastapi import APIRouter, Body, HTTPException

PLUGIN_DIR = Path(__file__).resolve().parent.parent


def _load(name: str, filename: str):
    """Always from the file: Hermes runs this one again after an update."""
    spec = importlib.util.spec_from_file_location(name, PLUGIN_DIR / filename)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


store = _load("hermes_whiteboard_store", "store.py")
picked = _load("hermes_whiteboard_picked", "picked.py")
kanban = _load("hermes_whiteboard_kanban", "kanban.py")

routes = APIRouter()
# What Hermes hands build_router. Its ``services`` belong to the profile of the current request.
_dashboard = None


class _Backend:
    """Hermes mounts the router ``build_router`` returns."""

    def build_router(self, dashboard):
        global _dashboard
        _dashboard = dashboard
        return routes


dashboard_backend = _Backend()


def _data_dir() -> Path:
    """The data folder of the profile this request is for."""
    try:
        path = _dashboard.services.data_dir
    except RuntimeError as exc:  # the plugin is not switched on in that profile
        raise HTTPException(404, str(exc)) from None
    return store.make_data_dir(path)


def _hermes_home() -> Path:
    """That profile's Hermes home, which picked files may not be in."""
    return _data_dir().parent.parent


@routes.get("/inbox")
def inbox() -> dict:
    return {"entries": store.Inbox(_data_dir()).list(), "follow": store.Follow(_data_dir()).for_page()}


@routes.post("/links")
def links(body: dict = Body(...)) -> dict:
    return {"stored": store.Links(_data_dir()).set(body.get("links"))}


@routes.post("/inbox/{entry_id}/ack")
def ack(entry_id: str) -> dict:
    return {"removed": store.Inbox(_data_dir()).ack(entry_id)}


@routes.post("/sharing")
def sharing(body: dict = Body(...)) -> dict:
    boards = store.Boards(_data_dir())
    boards.set_sharing(bool(body.get("on")))
    return boards.sharing()


@routes.put("/boards/{board_id}")
def put_board(board_id: str, body: dict = Body(...)) -> dict:
    boards = store.Boards(_data_dir())
    if not boards.sharing()["on"] or str(body.get("id")) != board_id:
        return {"stored": False}
    return {"stored": boards.put(body)}


@routes.delete("/boards/{board_id}")
def delete_board(board_id: str) -> dict:
    return {"removed": store.Boards(_data_dir()).remove(board_id)}


@routes.post("/boards/prune")
def prune(body: dict = Body(...)) -> dict:
    keep = body.get("keep") if isinstance(body.get("keep"), list) else []
    return {"removed": store.Boards(_data_dir()).prune([str(k) for k in keep])}


@routes.post("/picked-file/write")
def write_picked_file(body: dict = Body(...)) -> dict:
    return picked.write_text(body.get("path"), body.get("text"), _hermes_home())


@routes.get("/kanban/boards")
def kanban_boards() -> dict:
    return kanban.boards()


@routes.post("/kanban/cards")
def kanban_cards(body: dict = Body(...)) -> dict:
    return kanban.create_cards(body.get("board"), body.get("cards"), start=body.get("start") is True)


@routes.get("/kanban/board/{slug}")
def kanban_board(slug: str) -> dict:
    return kanban.read_board(slug)
