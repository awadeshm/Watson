import sqlite3
from datetime import UTC, datetime

import pytest

from watson import ai, db
from watson.core import WatsonError, projects, reviews, tasks
from watson.model import me
from watson.sources import sync, whatsapp

GROUP, PERSON, OTHER = "120363@g.us", "919800000001@s.whatsapp.net", "919800000002@s.whatsapp.net"


def ts(day: str, hh: int = 10) -> float:
    return datetime.fromisoformat(f"{day}T{hh:02d}:00:00+00:00").timestamp() - whatsapp.APPLE_EPOCH


class FakeWhatsApp:
    """A ChatStorage.sqlite with the tables and columns Watson reads."""

    def __init__(self, path):
        self.path, self.pk = path, 0
        c = sqlite3.connect(path)
        c.executescript("""
            CREATE TABLE ZWACHATSESSION (Z_PK INTEGER PRIMARY KEY, ZCONTACTJID, ZPARTNERNAME, ZSESSIONTYPE,
                ZLASTMESSAGEDATE, ZARCHIVED, ZREMOVED);
            CREATE TABLE ZWAMESSAGE (Z_PK INTEGER PRIMARY KEY, ZCHATSESSION, ZMESSAGEDATE, ZMESSAGETYPE, ZTEXT,
                ZISFROMME, ZPUSHNAME, ZFROMJID, ZMEDIAITEM, ZGROUPMEMBER);
            CREATE TABLE ZWAMEDIAITEM (Z_PK INTEGER PRIMARY KEY, ZTITLE);
            CREATE TABLE ZWAGROUPMEMBER (Z_PK INTEGER PRIMARY KEY, ZCONTACTNAME, ZFIRSTNAME, ZMEMBERJID);
            INSERT INTO ZWAGROUPMEMBER VALUES (1, 'Rahul Kreg', 'Rahul', '919800000003@s.whatsapp.net');""")
        for pk, (jid, name, kind) in enumerate([(GROUP, "Perse x Kreg", 1), (PERSON, "Jane", 0),
                                                 (OTHER, "Bob", 0), ("status@broadcast", None, 3)], 1):
            c.execute("INSERT INTO ZWACHATSESSION VALUES (?,?,?,?,?,0,0)", (pk, jid, name, kind, ts("2026-11-20")))
        c.commit()
        c.close()

    def add(self, jid, text, day, *, me_=False, type_=0, member=None, caption=None, hh=10):
        c = sqlite3.connect(self.path)
        chat = c.execute("SELECT Z_PK FROM ZWACHATSESSION WHERE ZCONTACTJID = ?", (jid,)).fetchone()[0]
        media = None
        if caption:
            media = c.execute("INSERT INTO ZWAMEDIAITEM (ZTITLE) VALUES (?)", (caption,)).lastrowid
        c.execute("INSERT INTO ZWAMESSAGE (ZCHATSESSION, ZMESSAGEDATE, ZMESSAGETYPE, ZTEXT, ZISFROMME, ZPUSHNAME,"
                  " ZFROMJID, ZMEDIAITEM, ZGROUPMEMBER) VALUES (?,?,?,?,?,?,?,?,?)",
                  (chat, ts(day, hh), type_, text, int(me_), None, jid, media, member))
        c.execute("UPDATE ZWACHATSESSION SET ZLASTMESSAGEDATE = ? WHERE Z_PK = ?", (ts(day, hh), chat))
        c.commit()
        c.close()


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("WATSON_OWNER_EMAIL", "awadesh@simplifys.com")
    fake = FakeWhatsApp(tmp_path / "ChatStorage.sqlite")
    monkeypatch.setattr(whatsapp, "DB_PATH", fake.path)
    conn = db.connect(tmp_path / "w.db")
    projects.create_project(conn, me("t"), "Perse", "client", key="PERSE")
    prompts = []

    def ask(prompt, schema, **kw):
        prompts.append(prompt)
        if schema is not whatsapp.SCHEMA:
            return {"matches": []}
        new = prompt.split("=== NEW MESSAGES ===", 1)[1]
        items, done = [], []
        if "send the revised quote" in new:
            items.append({"title": "Send Rahul the revised quote", "owner": "me", "owner_name": "Awadesh",
                          "project_key": None, "due_date": "2026-11-21", "priority": None,
                          "details": "Rahul asked for it", "quote": "Awadesh can you send the revised quote"})
        if "someone check the login" in new:
            items.append({"title": "Check the login bug", "owner": "unclear", "owner_name": None,
                          "project_key": "PERSE", "due_date": None, "priority": None,
                          "details": "asked of the group", "quote": "can someone check the login"})
        if "Rahul will update the deck" in new:
            items.append({"title": "Update the deck", "owner": "other", "owner_name": "Rahul",
                          "project_key": None, "due_date": None, "priority": None, "details": "", "quote": ""})
        if "quote sent" in new:
            done.append({"task": "PERSE-1", "evidence": "quote sent"})
        return {"items": items, "done": done}
    monkeypatch.setattr(ai, "ask_json", ask)
    yield conn, fake, prompts
    conn.close()


def test_lists_chats_and_reads_only_chats_turned_on_from_their_start_date(env):
    conn, fake, prompts = env
    names = {c["name"]: c for c in whatsapp.list_chats()}
    assert set(names) == {"Perse x Kreg", "Jane", "Bob"}  # no broadcasts / status
    assert names["Perse x Kreg"]["is_group"] and not names["Jane"]["is_group"]

    fake.add(GROUP, "Awadesh can you send the revised quote by tomorrow (old)", "2026-10-20", member=1)
    fake.add(GROUP, "Awadesh can you send the revised quote by tomorrow", "2026-11-20", member=1)
    fake.add(GROUP, "Also can someone check the login on staging", "2026-11-20", member=1, hh=11)
    fake.add(GROUP, "Rahul will update the deck", "2026-11-20", hh=12, me_=True)
    fake.add(GROUP, None, "2026-11-20", type_=1, caption="screenshot of the error", member=1, hh=13)
    fake.add(OTHER, "Bob's private chat: send the revised quote", "2026-11-20")  # never turned on

    chat = whatsapp.watch(conn, me("t"), GROUP, project="PERSE")
    assert chat["since"] == "2026-11-01"
    src = whatsapp.source(conn)
    assert src["owner"] == "awadesh@simplifys.com"

    out = whatsapp.process_pending(conn)
    assert out[0]["created"] == 1 and out[0]["to_review"] == 1
    (p,) = [x for x in prompts if "=== NEW MESSAGES ===" in x]
    assert "(old)" not in p and "Bob's private chat" not in p           # before start / chat off
    assert "Rahul Kreg:" in p and "(me): Rahul will update" in p
    assert "[image: screenshot of the error]" in p
    (t,) = tasks.list_tasks(conn, project="PERSE")
    assert (t["ref"], t["title"], t["due_date"]) == ("PERSE-1", "Send Rahul the revised quote", "2026-11-21")
    assert t["source_id"] == src["id"]
    (rv,) = [r for r in reviews.list_reviews(conn) if r["kind"] == "whatsapp_item"]
    assert rv["payload"]["title"] == "Check the login bug"

    # nothing new: no AI call; the database didn't change
    n = len(prompts)
    sync.sync_source(conn, src["id"])
    assert whatsapp.process_pending(conn) == [] and len(prompts) == n

    # a later message closes the task; Add on the review creates the other task
    fake.add(GROUP, "quote sent, thanks", "2026-11-22", me_=True)
    assert sync.sync_source(conn, src["id"])["status"] == "skipped"
    out = whatsapp.process_pending(conn)
    assert out[0]["closed"] == ["PERSE-1"]
    assert "Rahul will update" in prompts[-1].split("=== NEW MESSAGES ===")[0]  # earlier context
    assert tasks.get_task(conn, "PERSE-1")["status"] == "done"
    reviews.resolve(conn, me("t"), rv["id"], "add")
    assert tasks.get_task(conn, "PERSE-2")["title"] == "Check the login bug"


def test_one_to_one_chat_and_turning_off(env):
    conn, fake, prompts = env
    fake.add(PERSON, "Hi, can you send the revised quote?", "2026-11-25")
    chat = whatsapp.watch(conn, me("t"), PERSON)
    whatsapp.process_pending(conn)
    (t,) = tasks.list_tasks(conn)
    assert t["project_key"] == "IN" and t["source_url"] == "https://wa.me/919800000001"
    assert "Jane: Hi, can you send" in prompts[-1] and "one-to-one WhatsApp chat with Jane" in prompts[-1]

    whatsapp.update_chat(conn, me("t"), chat["id"], enabled=False)
    fake.add(PERSON, "and someone check the login", "2026-11-26")
    sync.sync_source(conn, whatsapp.source(conn)["id"])
    assert whatsapp.process_pending(conn) == []
    # back on: carries on from where it stopped
    whatsapp.update_chat(conn, me("t"), chat["id"], enabled=True)
    whatsapp.process_pending(conn)
    assert "send the revised quote" not in prompts[-1].split("=== NEW MESSAGES ===")[1]


def test_unreadable_database_is_a_clear_error(env, monkeypatch, tmp_path):
    monkeypatch.setattr(whatsapp, "DB_PATH", tmp_path / "missing.sqlite")
    with pytest.raises(WatsonError, match="Full Disk Access"):
        whatsapp.list_chats()
    assert not whatsapp.status(env[0])["readable"]
