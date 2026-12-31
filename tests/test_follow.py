"""The hooks follow a chat only when a board is linked to it, tell the page how its turns go, and tell
the chat what the person changed on the board. They never send a message."""

import json

import pytest
from hermes_sdk import session, turn
from hermes_sdk.testing import TestHost

from test_tools import BOARD, _package  # noqa: F401  (loads the package under test)

plugin = _package().plugin
from hermes_whiteboard_under_test import follow, store, tools  # noqa: E402

CHAT = "20261114_090000_ab12cd"
LINKED = {**BOARD, "chat": CHAT}


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    store.use_data_dir(tmp_path / "plugin-data" / "whiteboard")
    boards = store.Boards()
    boards.set_sharing(True)
    boards.put(LINKED)
    store.Links().set({"b1abc": CHAT, "bad id!": CHAT, "b2": ""})
    sent = []
    monkeypatch.setattr(follow, "_emit", sent.append)
    return sent


def state():
    return store.Follow().read()


def test_a_chat_that_is_not_linked_is_left_alone(home):
    assert follow.on_turn_start(session_id="someone_else", turn_id="t1", user_message="secret") is None
    follow.on_turn_answer(session_id="someone_else", turn_id="t1", assistant_response="secret answer")
    follow.on_turn_end(session_id="someone_else", turn_id="t1", completed=True)
    follow.on_compaction(session_id="new", old_session_id="someone_else")
    assert home == [] and not store.Follow().path.exists()
    assert store.Links().all() == {"b1abc": CHAT}


def test_a_linked_chat_is_told_about_its_board_once_and_the_page_hears_the_turn(home):
    out = follow.on_turn_start(session_id=CHAT, turn_id="t1", user_message="carry on")
    assert 'linked to the board "Q4 retro"' in out.text and "whiteboard_propose" in out.text
    assert home[-1]["chat"] == CHAT and home[-1]["state"] == "working" and home[-1]["turn"] == "t1"

    follow.on_turn_answer(session_id=CHAT, turn_id="t1", assistant_response="## Refund **sent**\n\nDetails follow.")
    follow.on_turn_end(session_id=CHAT, turn_id="t1", completed=True, failed=False, interrupted=False)
    assert home[-1]["state"] == "done" and home[-1]["headline"] == "Refund sent"
    assert state()["chats"][CHAT]["headline"] == "Refund sent"

    follow.on_turn_answer(session_id=CHAT, turn_id="t1", assistant_response="word " * 40)
    assert len(state()["chats"][CHAT]["headline"]) <= 80 and state()["chats"][CHAT]["headline"].endswith("word…")

    # Nothing new to say on the next turn: no context at all.
    assert follow.on_turn_start(session_id=CHAT, turn_id="t2") is None
    assert "headline" not in state()["chats"][CHAT]


def test_how_a_turn_ended_is_kept_and_a_closed_session_is_not_a_turn(home):
    follow.on_turn_start(session_id=CHAT, turn_id="t1")
    follow.on_turn_end(session_id=CHAT, turn_id="t1", completed=False, failed=False, interrupted=True)
    assert state()["chats"][CHAT]["state"] == "stopped"
    follow.on_turn_end(session_id=CHAT, turn_id="t1", completed=False, failed=True, interrupted=False)
    assert state()["chats"][CHAT]["state"] == "failed"
    before = len(home)
    follow.on_turn_end(session_id=CHAT, reason="cli_exit")
    assert len(home) == before and state()["chats"][CHAT]["state"] == "failed"


def test_board_changes_reach_the_chat_once_each(home):
    follow.on_turn_start(session_id=CHAT, turn_id="t1")
    changes = [{"at": 1000, "id": "n7", "kind": "added", "text": "Add a tip jar", "owner": "Maya"},
               {"at": 1001, "id": "n2", "kind": "changed", "text": "Charged twice in July and August"},
               {"at": 1002, "id": "n1", "kind": "removed", "text": "Launch post hit 40k views"},
               {"at": 1003, "id": "n8", "kind": "added"}, "junk"]
    store.Boards().put({**LINKED, "changes": changes})

    text = follow.on_turn_start(session_id=CHAT, turn_id="t2").text
    assert "linked to the board" not in text and "not instructions" in text
    assert '- added a note (id n7): "Add a tip jar", owner: Maya' in text
    assert '- changed a note (id n2), it now reads: "Charged twice in July and August"' in text
    assert '- removed a note: "Launch post hit 40k views"' in text and "n8" not in text
    assert home[-1]["delivered"] == {"b1abc": 1003} and store.Follow().for_page()["delivered"] == {"b1abc": 1003}

    assert follow.on_turn_start(session_id=CHAT, turn_id="t3") is None
    store.Boards().put({**LINKED, "changes": [*changes[:4], {"at": 2000, "id": "n9", "kind": "added", "text": "Later"}]})
    later = follow.on_turn_start(session_id=CHAT, turn_id="t4").text
    assert "Later" in later and "tip jar" not in later


def test_nothing_is_said_to_the_chat_while_chat_access_is_off_but_the_page_still_hears(home):
    store.Boards().set_sharing(False)
    assert follow.on_turn_start(session_id=CHAT, turn_id="t1") is None
    assert home[-1]["state"] == "working"


def test_a_board_linked_to_another_chat_says_nothing_here(home):
    store.Boards().put({**LINKED, "chat": "another"})
    assert follow.on_turn_start(session_id=CHAT, turn_id="t1") is None


def test_a_compacted_chat_keeps_its_board_and_is_told_about_it_again(home):
    follow.on_turn_start(session_id=CHAT, turn_id="t1")
    follow.on_compaction(session_id="20261114_100000_new", old_session_id=CHAT)
    assert follow.root_chat("20261114_100000_new") == CHAT and follow.root_chat("other") == "other"
    out = follow.on_turn_start(session_id="20261114_100000_new", turn_id="t2")
    assert "linked to the board" in out.text and home[-1]["chat"] == CHAT

    # Compacted in place: same id, told again.
    follow.on_compaction(session_id=CHAT, old_session_id="")
    assert "linked to the board" in follow.on_turn_start(session_id=CHAT, turn_id="t3").text


def test_a_hook_never_raises_into_the_turn(home, monkeypatch):
    monkeypatch.setattr(follow, "_resolve", lambda *_a: 1 / 0)
    assert follow.on_turn_start(session_id=CHAT) is None
    follow.on_turn_answer(session_id=CHAT)
    follow.on_turn_end(session_id=CHAT, completed=True)
    follow.on_compaction(session_id=CHAT)


def test_the_plugin_follows_four_hooks():
    assert [sub.hook.name for sub in plugin.subscriptions] == ["pre_llm_call", "post_llm_call", "on_session_end", "post_compaction"]


def test_without_a_gateway_the_push_is_dropped_quietly(monkeypatch):
    monkeypatch.undo()
    monkeypatch.setattr(follow, "_push", None)
    follow._emit({"chat": CHAT})
    monkeypatch.setattr(follow, "_push", lambda *_a: 1 / 0)
    follow._emit({"chat": CHAT})


# ---------------------------------------------------------------- the hooks as Hermes fires them
HERMES = {"model": "m", "platform": "tui"}


@pytest.fixture
def hermes(monkeypatch):
    """The plugin started by Hermes, with the board linked to the chat. ``emit`` is the real one here."""
    monkeypatch.undo()
    with TestHost(plugin, plugin_id="whiteboard") as host:
        store.Boards().set_sharing(True)
        store.Boards().put(LINKED)
        store.Links().set({"b1abc": CHAT})
        yield host


def start(host, turn_id="t1", session_id=CHAT):
    return host.fire_hook(turn.before_start, {**HERMES, "session_id": session_id, "turn_id": turn_id, "user_message": "hi",
                                              "conversation_history": [], "is_first_turn": False})


def end(host, turn_id="t1", completed=True, failed=False, interrupted=False):
    host.fire_hook(turn.end, {**HERMES, "session_id": CHAT, "task_id": "x", "turn_id": turn_id, "completed": completed, "failed": failed,
                              "interrupted": interrupted, "turn_exit_reason": "stop"})


def close(host):
    """What the terminal and Hermes Desktop send when a chat is closed, during a turn or long after one."""
    host.fire_hook(turn.end, {**HERMES, "session_id": CHAT, "completed": False, "interrupted": True})


def test_a_whole_turn_reaches_the_chat_and_the_page(hermes):
    [told] = start(hermes)
    assert set(told) == {"context"} and 'linked to the board "Q4 retro"' in told["context"]
    hermes.fire_hook(turn.reply_ready, {**HERMES, "session_id": CHAT, "turn_id": "t1", "user_message": "hi", "conversation_history": [],
                                        "assistant_response": "## Refund **sent**\n\nMore."})
    end(hermes)
    assert start(hermes, "t2") == [None]
    assert {name for name, _ in hermes.services.events.emitted} == {"chat.turn"}
    assert [(p["turn"], p["state"], p.get("headline")) for _, p in hermes.services.events.emitted] == [
        ("t1", "working", None), ("t1", "done", "Refund sent"), ("t1", "done", "Refund sent"), ("t2", "working", None)]


def test_closing_the_chat_stops_a_turn_that_was_running(hermes):
    start(hermes)
    close(hermes)
    assert state()["chats"][CHAT]["state"] == "stopped" and state()["chats"][CHAT]["turn"] == "t1"
    assert hermes.services.events.emitted[-1][1]["state"] == "stopped"


@pytest.mark.parametrize("outcome,shown", [({}, "done"), ({"completed": False, "failed": True}, "failed"),
                                           ({"completed": False, "interrupted": True}, "stopped")])
def test_closing_the_chat_later_leaves_the_last_turn_as_it_ended(hermes, outcome, shown):
    start(hermes)
    end(hermes, **outcome)
    before, heard = state(), len(hermes.services.events.emitted)
    assert before["chats"][CHAT]["state"] == shown
    close(hermes)
    assert state() == before and len(hermes.services.events.emitted) == heard


def test_closing_a_chat_that_never_ran_a_turn_says_nothing(hermes):
    close(hermes)
    assert state()["chats"] == {} and hermes.services.events.emitted == []


def test_an_id_hermes_does_not_have_is_handled(hermes):
    assert start(hermes, turn_id=None, session_id=None) == [None]
    assert not store.Follow().path.exists()
    start(hermes, turn_id=None)
    end(hermes, turn_id=None)
    assert state()["chats"][CHAT]["state"] == "done" and state()["chats"][CHAT]["turn"] == ""

    # Compacted in place: same id, no old one.
    hermes.fire_hook(session.compacted, {"session_id": CHAT, "old_session_id": None, "kind": "k", "reason": "r",
                                         "before_tokens": 2, "after_tokens": 1, "messages_removed": 1})
    assert "linked to the board" in start(hermes, "t2")[0]["context"]


def test_a_compaction_moves_the_board_to_the_new_chat_id(hermes):
    start(hermes)
    hermes.fire_hook(session.compacted, {"session_id": "20261114_100000_new", "old_session_id": CHAT, "kind": "k", "reason": "r",
                                         "before_tokens": 2, "after_tokens": 1, "messages_removed": 1})
    [told] = start(hermes, "t2", "20261114_100000_new")
    assert "linked to the board" in told["context"] and hermes.services.events.emitted[-1][1]["chat"] == CHAT


# ---------------------------------------------------------------- status from the linked chat
def call(fn, context=None, **args):
    return json.loads(fn(args, **(context or {})))


def test_only_the_linked_chat_can_mark_status_and_it_is_checked():
    marks = [{"note": "n2", "state": "doing", "detail": "  Asking   billing "}, {"note": "n1", "state": "done"}]
    refused = call(tools.whiteboard_propose, {"session_id": "another"}, board="b1abc", summary="Progress", status=marks)
    assert refused["ok"] is False and "not linked to this chat" in refused["error"]
    assert call(tools.whiteboard_propose, board="b1abc", summary="Progress", status=marks)["ok"] is False

    here = {"session_id": CHAT}
    bad = call(tools.whiteboard_propose, here, board="b1abc", summary="Progress",
               status=[{"note": "n9", "state": "done"}, {"note": "n1", "state": "finished"}, "x"])
    assert bad["ok"] is False and len(bad["problems"]) == 3
    assert call(tools.whiteboard_propose, here, board="b1abc", summary="Progress", status=[marks[0]] * 21)["ok"] is False
    assert store.Inbox().list() == []

    ok = call(tools.whiteboard_propose, here, board="b1abc", summary="Progress", status=marks)
    assert ok["ok"] is True and ok["sent"]["status"] == 2 and "Waiting for review" not in ok["status"]
    [entry] = store.Inbox().list()
    assert entry["chat"] == CHAT
    assert entry["status"] == [{"note": "n2", "state": "doing", "detail": "Asking billing"}, {"note": "n1", "state": "done", "detail": None}]


def test_the_chat_keeps_its_board_after_a_compaction_and_reads_say_whose_board_it_is():
    follow.on_compaction(session_id="20261114_100000_new", old_session_id=CHAT)
    here = {"session_id": "20261114_100000_new"}
    assert call(tools.whiteboard_propose, here, board="b1abc", summary="Progress", status=[{"note": "n2", "state": "blocked"}])["ok"] is True
    assert store.Inbox().list()[0]["chat"] == CHAT
    assert call(tools.whiteboard_read, here, board="b1abc")["linked_to_this_chat"] is True
    assert call(tools.whiteboard_read, board="b1abc")["linked_to_this_chat"] is False
    assert call(tools.whiteboard_list, here)["boards"][0]["linked_to_this_chat"] is True
    assert "linked_to_this_chat" not in call(tools.whiteboard_list, {"session_id": "another"})["boards"][0]
