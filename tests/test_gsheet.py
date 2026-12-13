import pytest

from watson import ai, db
from watson.core import WatsonError, projects, reviews, tasks
from watson.model import me, watson
from watson.sources import gsheet, sync

FID = "1ApmuZhaqBS_zO4AAN-LU_anZFrMKB22kx7Jyx_FGOG0"
URL = f"https://docs.google.com/spreadsheets/d/{FID}/edit?gid=0#gid=0"
HEADER = "Task No.,Panel,Task description,Assigned to,Priority,Status\n"


class Resp:
    def __init__(self, data=None, text=""):
        self._d, self.text = data, text

    def json(self):
        return self._d


class FakeDrive:
    def __init__(self):
        self.version, self.csv, self.exports = "1", HEADER, 0

    def get(self, url, **params):
        if url.endswith("/export"):
            self.exports += 1
            return Resp(text=self.csv)
        return Resp({"name": "[Ratsense-V2] Task list", "version": self.version,
                     "mimeType": "application/vnd.google-apps.spreadsheet"})

    def set(self, rows):
        self.csv, self.version = HEADER + rows, str(int(self.version) + 1)


@pytest.fixture
def env(tmp_path, monkeypatch):
    conn = db.connect(tmp_path / "w.db")
    projects.create_project(conn, me("t"), "Ratsense", "client", key="RATS")
    with conn:
        conn.execute("INSERT INTO sources (kind, locator, name, project_id, config, created_at)"
                     " VALUES ('google', 'awadesh@simplifys.com', 'a', NULL, '{}', '2026-01-01T00:00:00Z')")
    drive = FakeDrive()
    monkeypatch.setattr(gsheet, "_session", lambda account: drive)
    calls = {"map": 0, "match": []}

    def ask(prompt, schema, **kw):
        if schema is gsheet.MAP_SCHEMA:
            calls["map"] += 1
            return {"title": 2, "details": [1], "id": 0, "status": 5, "assignee": 3, "priority": 4, "end_date": None,
                    "statuses": [{"value": v, "watson": w} for v, w in
                                 [("done", "done"), ("todo", "todo"), ("hold", "deferred"), ("", "todo"),
                                  ("in-progress", "in_progress"), ("cancelled", "cancelled"),
                                  ("awaiting client response", "blocked")]]}
        if schema is gsheet.STATUS_SCHEMA:
            calls["map"] += 1
            return {"statuses": [{"value": "ready to verify", "watson": "in_progress"}]}
        calls["match"].append(prompt)
        return {"matches": []}
    monkeypatch.setattr(ai, "ask_json", ask)
    yield conn, drive, calls
    conn.close()


def test_sheet_rows_become_tasks_without_history_and_follow_the_sheet(env):
    conn, drive, calls = env
    with pytest.raises(WatsonError, match="isn't a Google Sheets link"):
        gsheet.link(conn, me("t"), "RATS", "https://example.com/x")
    src = gsheet.link(conn, me("t"), "RATS", URL)
    assert src["kind"] == "gsheet" and src["config"]["account"] == "awadesh@simplifys.com"
    assert gsheet.link(conn, me("t"), "RATS", URL)["id"] == src["id"]  # linking twice is a no-op

    drive.set("RWEB01,Report,Add CSV export,Akash,Low,Done\n"
              "RWEB02,Report,Weekly report not sent,Sushma,High,In-progress\n"
              "RWEB03,Iframe,Simpple integration,Bhaskar,Medium,Hold\n"
              "RWEB04,Map,Static map zoom,,,Awaiting client response\n")
    r = sync.sync_source(conn, src["id"])
    assert r["status"] == "ok" and r["created"] == 4          # history comes in as Done
    assert tasks.get_task(conn, "RATS-1")["status"] == "done"
    got = {t["title"]: t for t in tasks.list_tasks(conn, project="RATS")}
    assert got["RWEB02: Weekly report not sent"]["status"] == "in_progress"
    assert got["RWEB02: Weekly report not sent"]["priority"] == "high"
    assert got["RWEB02: Weekly report not sent"]["assignee"] == "Sushma"
    assert got["RWEB04: Static map zoom"]["assignee"] is None
    assert got["RWEB03: Simpple integration"]["status"] == "deferred"
    assert got["RWEB04: Static map zoom"]["status"] == "blocked"
    assert calls["map"] == 1

    # unchanged version: no export at all; same content: no AI
    n = drive.exports
    assert sync.sync_source(conn, src["id"])["status"] == "skipped" and drive.exports == n

    # RWEB02 done in the sheet -> Done; RWEB03 removed from the sheet -> review; mapping reused
    drive.set("RWEB01,Report,Add CSV export,Akash,Low,Done\n"
              "RWEB02,Report,Weekly report not sent,Sushma,High,Done\n"
              "RWEB04,Map,Static map zoom,,,Awaiting client response\n")
    sync.sync_source(conn, src["id"])
    assert tasks.get_task(conn, "RATS-2")["status"] == "done"
    assert any(x["kind"] == "removed_from_source" for x in reviews.list_reviews(conn))
    assert calls["map"] == 1

    # a new status value re-runs the mapping
    drive.set("RWEB04,Map,Static map zoom,,,Ready to verify\n")
    sync.sync_source(conn, src["id"])
    assert calls["map"] == 2


def test_same_task_from_another_source_is_matched_not_duplicated(env, monkeypatch):
    conn, drive, calls = env
    t = tasks.add_task(conn, me("t"), "Fix weekly report email", project="RATS")
    src = gsheet.link(conn, me("t"), "RATS", URL)
    drive.set("RWEB02,Report,Weekly report not sent,Sushma,High,In-progress\n")
    orig = ai.ask_json

    def ask(prompt, schema, **kw):
        if schema is gsheet.MAP_SCHEMA:
            return orig(prompt, schema)
        assert "Fix weekly report email" in prompt  # the project's other open tasks are offered
        return {"matches": [{"item": "n1", "task_id": t["id"], "confidence": 0.9, "reason": "same issue"}]}
    monkeypatch.setattr(ai, "ask_json", ask)
    r = sync.sync_source(conn, src["id"])
    assert r["created"] == 0 and len(tasks.list_tasks(conn, project="RATS")) == 1


def test_mine_means_unassigned_or_assigned_to_me(env, monkeypatch):
    conn, drive, calls = env
    monkeypatch.setenv("WATSON_OWNER_EMAIL", "awadesh@simplifys.com")
    from watson.core import users
    users.seed(conn)
    with conn:
        conn.execute("UPDATE users SET name = 'Awadesh Madhogaria'")
    src = gsheet.link(conn, me("t"), "RATS", URL)
    drive.set("R1,a,Mine alone,Awadesh,,ToDo\nR2,a,Shared,Awadesh/Sushma,,ToDo\n"
              "R3,a,Theirs,Sushma,,ToDo\nR4,a,Nobody,,,ToDo\n")
    sync.sync_source(conn, src["id"])
    mine = {t["title"] for t in tasks.list_tasks(conn, project="RATS", who="mine")}
    assert mine == {"R1: Mine alone", "R2: Shared", "R4: Nobody"}
    assert len(tasks.list_tasks(conn, project="RATS")) == 4


def test_deleted_task_stays_deleted_through_syncs(env):
    conn, drive, calls = env
    src = gsheet.link(conn, me("t"), "RATS", URL)
    drive.set("R1,a,Wrongly read row,,,ToDo\nR2,a,Real task,,,ToDo\n")
    sync.sync_source(conn, src["id"])
    t = next(t for t in tasks.list_tasks(conn, project="RATS") if t["title"] == "R1: Wrongly read row")
    tasks.delete_task(conn, me("t"), t["ref"])
    with pytest.raises(WatsonError):
        tasks.get_task(conn, t["ref"])
    # the row changes and later disappears: no new task, no review
    drive.set("R1,a,Wrongly read row,,,In-progress\nR2,a,Real task,,,ToDo\n")
    sync.sync_source(conn, src["id"])
    drive.set("R2,a,Real task,,,ToDo\n")
    sync.sync_source(conn, src["id"])
    assert [x["title"] for x in tasks.list_tasks(conn, project="RATS")] == ["R2: Real task"]
    assert not [r for r in reviews.list_reviews(conn) if r["kind"] == "removed_from_source"]
    assert next(p for p in projects.list_projects(conn) if p["key"] == "RATS")["n_todo"] == 1
    with pytest.raises(WatsonError, match="Only a person"):
        tasks.delete_task(conn, watson("gsheet"), "RATS-2")


def test_unlink_keeps_tasks_other_sources_list_and_deletes_the_rest(env):
    conn, drive, calls = env
    src = gsheet.link(conn, me("t"), "RATS", URL)
    drive.set("R1,a,Only in the sheet,,,ToDo\nR2,a,Also elsewhere,,,ToDo\n")
    sync.sync_source(conn, src["id"])
    other = projects.link_repo(conn, me("t"), "RATS", "acme/ratsense")
    t2 = next(t for t in tasks.list_tasks(conn, project="RATS") if t["title"] == "R2: Also elsewhere")
    with conn:
        conn.execute("INSERT INTO task_links (ref, source_title, source_status, fingerprint, raw, url, last_seen_at,"
                     " task_id, source_id, first_seen_at) VALUES ('TASKS.md','x','todo','f','{}',NULL,'t',?,?,'t')",
                     (t2["id"], other["id"]))
    r = projects.unlink_source(conn, me("t"), src["id"])
    assert (r["kept"], r["deleted"]) == (1, 1)
    left = tasks.list_tasks(conn, project="RATS")
    assert [t["title"] for t in left] == ["R2: Also elsewhere"] and left[0]["source_id"] == other["id"]
    assert src["id"] not in [s["id"] for s in projects.get_project(conn, "RATS")["sources"]]
    assert gsheet.link(conn, me("t"), "RATS", URL)["enabled"]  # can be linked again


def test_lettered_rows_become_subtasks_of_their_base_row(env):
    conn, drive, calls = env
    src = gsheet.link(conn, me("t"), "RATS", URL)
    drive.set("RWEB455,Panel,PestPac panel improvements,,,In-progress\n"
              "RWEB455A,Panel,Filter improvements,,,In-progress\n"
              "RWEB455-B,Panel,Edit permissions,,,Todo\n"
              "RWEB9A,Panel,No base row,,,Todo\n")
    sync.sync_source(conn, src["id"])
    got = {t["title"].split(":")[0]: t for t in tasks.list_tasks(conn, project="RATS")}
    base = got["RWEB455"]
    assert got["RWEB455A"]["parent_id"] == base["id"] and got["RWEB455-B"]["parent_id"] == base["id"]
    assert base["parent_id"] is None and got["RWEB9A"]["parent_id"] is None

    # a later row joins the existing parent; detaching one by hand stands
    tasks.set_parent(conn, me("t"), got["RWEB455A"]["id"], None)
    drive.set("RWEB455,Panel,PestPac panel improvements,,,In-progress\n"
              "RWEB455A,Panel,Filter improvements,,,In-progress\n"
              "RWEB455-B,Panel,Edit permissions,,,Todo\n"
              "RWEB455C,Panel,Refresh button,,,Todo\n")
    sync.sync_source(conn, src["id"])
    got = {t["title"].split(":")[0]: t for t in tasks.list_tasks(conn, project="RATS")}
    assert got["RWEB455C"]["parent_id"] == base["id"] and got["RWEB455A"]["parent_id"] is None


def _xlsx(rows: list[list], dates: set = frozenset()) -> bytes:
    """A minimal .xlsx: tabs 'Read me' and 'Issues' (active), inline strings, date-styled numbers."""
    import io
    import zipfile
    m = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    r = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
    def sheet(rows):
        out = []
        for i, row in enumerate(rows, 1):
            cells = []
            for j, v in enumerate(row):
                ref = f"{chr(65 + j)}{i}"
                if isinstance(v, (int, float)):
                    cells.append(f'<c r="{ref}"{" s=\"1\"" if (i, j) in dates else ""}><v>{v}</v></c>')
                elif v:
                    cells.append(f'<c r="{ref}" t="inlineStr"><is><t>{v}</t></is></c>')
            out.append(f'<row r="{i}">{"".join(cells)}</row>')
        return f'<worksheet {m}><sheetData>{"".join(out)}</sheetData></worksheet>'
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("xl/workbook.xml", f'<workbook {m} {r}><bookViews><workbookView activeTab="1"/></bookViews>'
                   '<sheets><sheet name="Read me" sheetId="1" r:id="rId1"/><sheet name="Issues" sheetId="2" r:id="rId2"/>'
                   '</sheets></workbook>')
        z.writestr("xl/_rels/workbook.xml.rels",
                   '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId1" Target="worksheets/sheet1.xml"/>'
                   '<Relationship Id="rId2" Target="/xl/worksheets/sheet2.xml"/></Relationships>')
        z.writestr("xl/styles.xml", f'<styleSheet {m}><numFmts><numFmt numFmtId="164" formatCode="dd\\ mmm\\ yyyy"/>'
                   '</numFmts><cellXfs><xf numFmtId="0"/><xf numFmtId="164"/></cellXfs></styleSheet>')
        z.writestr("xl/worksheets/sheet1.xml", sheet([["Read me first"]]))
        z.writestr("xl/worksheets/sheet2.xml", sheet(rows))
    return buf.getvalue()


def test_excel_file_in_drive_is_read_from_its_active_tab_below_a_title(env, monkeypatch):
    conn, drive, calls = env
    data = _xlsx([["Detailed issue register"], ["2 items, dates are targets"],
                  ["ID", "Requirement", "PIC", "Due", "Status"],
                  ["V01", "Duplicate report", "Awadesh", 46372, "Proposed / open"],
                  ["V02", "Room list confirmed", "Deanne", 46374, "Confirmed"]],
                 dates={(4, 3), (5, 3)})
    assert gsheet.xlsx_rows(data)[0] == "Issues"
    assert gsheet.xlsx_rows(data, "read me")[1] == [["Read me first"]]
    assert gsheet.xlsx_rows(data)[1][3] == ["V01", "Duplicate report", "Awadesh", "2026-12-16", "Proposed / open"]

    class Bin(Resp):
        content = data
    xget = drive.get
    drive.get = lambda url, **p: Bin() if p.get("alt") == "media" else (
        Resp({"name": "Register.xlsx", "version": drive.version, "mimeType": gsheet.XLSX}) if "/export" not in url
        else xget(url, **p))
    src = gsheet.link(conn, me("t"), "RATS", f"https://docs.google.com/spreadsheets/d/{FID}/edit?gid=98")
    assert src["config"]["tab"] == "Issues"

    def ask(prompt, schema, **kw):
        if schema is gsheet.MAP_SCHEMA:
            assert '"ID"' in prompt or "ID" in prompt
            return {"title": 1, "details": [3], "id": 0, "status": 4, "assignee": 2, "priority": None,
                    "end_date": None, "due": [3], "statuses": [{"value": "proposed / open", "watson": "todo"},
                                                   {"value": "confirmed", "watson": "done"}]}
        return {"matches": []}
    monkeypatch.setattr(ai, "ask_json", ask)
    r = sync.sync_source(conn, src["id"])
    assert r["status"] == "ok" and r["created"] == 2
    got = {t["title"]: t for t in tasks.list_tasks(conn, project="RATS", include_closed=True)}
    v1 = got["V01: Duplicate report"]
    assert v1["status"] == "todo" and v1["assignee"] == "Awadesh" and "Due: 2026-12-16" in v1["details"]
    assert v1["due_date"] == "2026-12-16"
    # A sheet mapped before due dates were imported is asked once which columns hold them.
    cfg = projects.get_source(conn, src["id"])["config"]
    del cfg["columns"]["due"]
    projects.update_source(conn, src["id"], config=cfg)
    asked = []
    monkeypatch.setattr(ai, "ask_json", lambda p, schema, **kw: asked.append(schema) or (
        {"due": []} if schema is gsheet.DUE_SCHEMA else {"matches": []}))
    sync.sync_source(conn, src["id"], force=True)
    assert asked[0] is gsheet.DUE_SCHEMA and projects.get_source(conn, src["id"])["config"]["columns"]["due"] == []
    assert got["V02: Room list confirmed"]["status"] == "done"
