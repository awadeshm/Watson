// Watson board: small vanilla JS. Every write is a JSON POST with X-Watson: 1.

async function api(path, body) {
  const res = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Watson": "1" },
    body: JSON.stringify(body || {}),
  });
  let data = {};
  try { data = await res.json(); } catch (_) {}
  if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
  return data;
}

function toast(msg, isErr, undo) {
  let el = document.querySelector(".toast");
  if (!el) { el = document.createElement("div"); el.className = "toast"; document.body.appendChild(el); }
  el.textContent = msg;
  el.classList.toggle("err", !!isErr);
  el.classList.toggle("has-undo", !!undo);
  if (undo) {
    const b = document.createElement("button");
    b.type = "button"; b.className = "toast-undo"; b.textContent = "Undo";
    b.onclick = () => { el.classList.remove("show", "has-undo"); runUndo(undo); };
    el.appendChild(b);
  }
  el.classList.add("show");
  clearTimeout(el._t);
  el._t = setTimeout(() => el.classList.remove("show", "has-undo"), undo ? 8000 : isErr ? 4000 : 1800);
}

// Undo a delete (Gmail-style): `undo` is a list of POST paths that put things back.
async function runUndo(paths) {
  try {
    for (const p of paths) await api(p, {});
    toast(paths.length === 1 ? "Restored" : `Restored ${paths.length}`);
  } catch (err) {
    toast(err.message, true);
    return;
  }
  setTimeout(() => location.reload(), 500);
}

// A delete that navigated away (task page) offers its Undo on the next page.
document.addEventListener("DOMContentLoaded", () => {
  let pending = null;
  try { pending = JSON.parse(sessionStorage.getItem("watson_undo") || "null"); sessionStorage.removeItem("watson_undo"); } catch (_) {}
  if (pending && Date.now() - pending.at < 10000) toast(pending.msg, false, pending.undo);
});

// -- Kanban ------------------------------------------------------------------
// Mouse: drag the whole card, title included (a plain click still opens the task).
// Touch: long-press (350ms) then drag; a quick swipe scrolls the board.
// Touch devices also get a status <select> on each card.

function setupKanban(board) {
  let drag = null;
  let swallowClick = false;

  async function moveTo(card, col) {
    const from = card.parentElement;
    if (!col || col === from.closest(".col")) return;
    col.querySelector(".col-body").prepend(card);
    recount();
    try {
      const r = await api(`/api/tasks/${card.dataset.ref}`, { status: col.dataset.status });
      card.querySelector("select").value = col.dataset.status;
      // A finished task is never overdue: hide its due / overdue / planned chips.
      card.querySelectorAll("[data-due]").forEach(c => c.classList.toggle("hidden", col.dataset.status === "done"));
      toast(Object.keys(r.applied).length ? `${card.dataset.ref} → ${col.dataset.label}` : "No change");
    } catch (e) {
      from.prepend(card); recount(); toast(e.message, true);
    }
  }

  function recount() {
    board.querySelectorAll(".col").forEach(c => {
      c.querySelector(".count").textContent = c.querySelectorAll(".kcard").length;
    });
  }

  function colAt(x, y) {
    const el = document.elementFromPoint(x, y);
    return el && el.closest(".col");
  }

  function start(card, e) {
    const r = card.getBoundingClientRect();
    const ghost = card.cloneNode(true);
    ghost.classList.add("ghost");
    ghost.style.width = r.width + "px";
    document.body.appendChild(ghost);
    card.classList.add("dragging");
    drag = { card, ghost, dx: e.clientX - r.left, dy: e.clientY - r.top, over: null };
    move(e);
    if (navigator.vibrate) navigator.vibrate(10);
  }

  function move(e) {
    if (!drag) return;
    drag.ghost.style.left = e.clientX - drag.dx + "px";
    drag.ghost.style.top = e.clientY - drag.dy + "px";
    const col = colAt(e.clientX, e.clientY);
    if (drag.over !== col) {
      drag.over && drag.over.classList.remove("drop");
      col && col.classList.add("drop");
      drag.over = col;
    }
  }

  function end(e) {
    if (!drag) return;
    const { card, ghost, over } = drag;
    ghost.remove();
    card.classList.remove("dragging");
    over && over.classList.remove("drop");
    drag = null;
    swallowClick = true;  // the click that follows a drag must not open the link
    setTimeout(() => { swallowClick = false; }, 0);
    if (e && over) moveTo(card, over);
  }

  board.addEventListener("pointerdown", e => {
    const card = e.target.closest(".kcard");
    if (!card || e.target.closest("select, button, input, [data-subs]") || e.button > 0) return;
    if (e.pointerType === "mouse") {
      const sx = e.clientX, sy = e.clientY;
      const onMove = ev => {
        if (!drag && Math.hypot(ev.clientX - sx, ev.clientY - sy) > 6) start(card, ev);
        move(ev);
      };
      const onUp = ev => {
        window.removeEventListener("pointermove", onMove);
        window.removeEventListener("pointerup", onUp);
        end(ev);
      };
      window.addEventListener("pointermove", onMove);
      window.addEventListener("pointerup", onUp);
    } else {
      const sx = e.clientX, sy = e.clientY;
      let last = e;
      const timer = setTimeout(() => start(card, last), 350);
      const onMove = ev => {
        last = ev;
        if (!drag && Math.hypot(ev.clientX - sx, ev.clientY - sy) > 8) cleanup();
        move(ev);
      };
      const onUp = ev => { cleanup(); end(ev); };
      const cleanup = () => {
        clearTimeout(timer);
        window.removeEventListener("pointermove", onMove);
        window.removeEventListener("pointerup", onUp);
        window.removeEventListener("pointercancel", onCancel);
      };
      const onCancel = () => { cleanup(); end(null); };
      window.addEventListener("pointermove", onMove);
      window.addEventListener("pointerup", onUp);
      window.addEventListener("pointercancel", onCancel);
    }
  });
  // Links and logos inside cards must not start the browser's own drag.
  board.addEventListener("dragstart", e => { if (e.target.closest(".kcard")) e.preventDefault(); });
  board.addEventListener("click", e => {
    if (swallowClick) { e.preventDefault(); e.stopPropagation(); swallowClick = false; }
  }, true);
  // While dragging on touch, stop the page from scrolling.
  board.addEventListener("touchmove", e => { if (drag) e.preventDefault(); }, { passive: false });

  board.addEventListener("change", e => {
    const sel = e.target.closest(".kcard select");
    if (!sel) return;
    const card = sel.closest(".kcard");
    moveTo(card, board.querySelector(`.col[data-status="${sel.value}"]`));
  });
}

// -- Forms: send only fields that changed, so only those become "mine" -------

function setupEditForm(form) {
  const initial = {};
  form.querySelectorAll("[name]").forEach(el => { initial[el.name] = el.value; });
  form.addEventListener("submit", async e => {
    e.preventDefault();
    const changes = {};
    form.querySelectorAll("[name]").forEach(el => {
      if (el.value !== initial[el.name]) changes[el.name] = el.value;
    });
    if (!Object.keys(changes).length) { toast("Nothing changed"); return; }
    const btn = form.querySelector("[type=submit]");
    btn.disabled = true;
    try {
      const r = await api(form.dataset.endpoint, changes);
      toast("Saved");
      const next = form.dataset.redirect ? form.dataset.redirect.replace("{ref}", r.ref || "").replace("{slug}", r.slug || "") : null;
      setTimeout(() => next ? (location.href = next) : location.reload(), 400);
    } catch (err) {
      toast(err.message, true);
      btn.disabled = false;
    }
  });
}

function setupCreateForm(form) {
  form.addEventListener("submit", async e => {
    e.preventDefault();
    const body = {};
    form.querySelectorAll("[name]").forEach(el => { if (el.value !== "") body[el.name] = el.value; });
    const btn = form.querySelector("[type=submit]");
    btn.disabled = true;
    try {
      const r = await api(form.dataset.endpoint, body);
      location.href = form.dataset.redirect.replace("{ref}", r.ref || "").replace("{slug}", r.slug || "");
    } catch (err) {
      toast(err.message, true);
      btn.disabled = false;
    }
  });
}

// -- Search boxes: <input data-filter="#list"> hides rows whose data-text doesn't match --

document.addEventListener("input", e => {
  const box = e.target.closest("[data-filter]");
  if (!box) return;
  const q = box.value.trim().toLowerCase();
  document.querySelectorAll(`${box.dataset.filter} > [data-text]`).forEach(el => {
    el.hidden = Boolean(q) && !el.dataset.text.includes(q);
  });
});

// -- Copy buttons: data-copy="#textarea" -------------------------------------

document.addEventListener("click", async e => {
  const btn = e.target.closest("[data-copy]");
  if (!btn) return;
  const el = document.querySelector(btn.dataset.copy);
  try {
    await navigator.clipboard.writeText(el.value ?? el.textContent);
    toast("Copied");
  } catch {
    el.select?.();
    toast("Press ⌘C to copy", true);
  }
});

// -- Buttons: data-post="/api/..." data-body='{"decision":"keep"}' ------------

document.addEventListener("click", async e => {
  const btn = e.target.closest("[data-post]");
  if (!btn) return;
  e.preventDefault();
  if (btn.dataset.confirm && btn.dataset.armed !== "1") {
    btn.dataset.armed = "1";
    btn.dataset.label = btn.innerHTML;
    btn.textContent = btn.dataset.confirm;
    setTimeout(() => { btn.dataset.armed = ""; btn.innerHTML = btn.dataset.label; }, 3000);
    return;
  }
  btn.disabled = true;
  try {
    const r = await api(btn.dataset.post, JSON.parse(btn.dataset.body || "{}"));
    const undo = r.undo ? [r.undo] : null;
    toast(r.message || "Done", false, undo);
    if (r.redirect) {
      if (undo) try { sessionStorage.setItem("watson_undo", JSON.stringify({ msg: r.message, undo, at: Date.now() })); } catch (_) {}
      setTimeout(() => (location.href = r.redirect), undo ? 0 : 400);
      return;
    }
    if (r.remove) {
      const col = btn.closest(".col");
      btn.closest(r.remove)?.remove();
      if (col) col.querySelector(".count").textContent = col.querySelectorAll(".kcard").length;
      return;
    }
    const row = btn.closest("[data-remove-on-done]");
    if (row) row.remove(); else setTimeout(() => location.reload(), 500);
  } catch (err) {
    toast(err.message, true);
    btn.disabled = false;
  }
});

document.addEventListener("DOMContentLoaded", () => {
  document.querySelectorAll(".kanban").forEach(setupKanban);
  document.querySelectorAll("form[data-edit]").forEach(setupEditForm);
  document.querySelectorAll("form[data-create]").forEach(setupCreateForm);
});

// -- Inbox triage: move a task by picking a project; bulk move; AI suggestions --

async function moveTasks(rows, project) {
  let moved = 0;
  for (const row of rows) {
    try {
      if (row.dataset.review) {
        // an item waiting for my decision: change the project it will be added to; it stays here
        if (!["meeting_item", "whatsapp_item"].includes(row.dataset.kind)) continue;
        const r = await api(`/api/reviews/${row.dataset.review}/project`, { project });
        const sel = row.querySelector("[data-inbox-move]");
        if (sel) { sel.querySelector('option[value=""]')?.remove(); sel.value = project; }
        row.querySelector("[data-inbox-suggestion]")?.classList.add("hidden");
        moved++;
        if (rows.length === 1) toast(r.message);
        continue;
      }
      const r = await api(`/api/tasks/${row.dataset.ref}`, { project_id: project });
      row.style.transition = "opacity .25s";
      row.style.opacity = "0";
      setTimeout(() => row.remove(), 250);
      moved++;
      if (rows.length === 1) toast(`Moved to ${r.ref}`);
    } catch (err) {
      toast(`${row.dataset.ref}: ${err.message}`, true);
    }
  }
  if (rows.length > 1) toast(`Moved ${moved} of ${rows.length}`);
  setTimeout(() => { if (!document.querySelector(".inbox-row")) location.reload(); }, 400);
}

// Bulk decisions on review rows: accept / decline mean the kind's own yes / no.
const DECISIONS = {
  accept: { meeting_item: "add", whatsapp_item: "add", possible_duplicate: "merge",
            removed_from_source: "done", confirm_task_files: "confirm" },
  decline: { meeting_item: "skip", whatsapp_item: "skip", possible_duplicate: "keep",
             removed_from_source: "keep", confirm_task_files: "reject" },
};

async function decideRows(rows, choice) {
  let n = 0;
  for (const row of rows) {
    const decision = DECISIONS[choice]?.[row.dataset.kind];
    if (!row.dataset.review || !decision) continue;
    try {
      await api(`/api/reviews/${row.dataset.review}`, { decision });
      row.remove();
      n++;
    } catch (err) {
      toast(`${err.message}`, true);
    }
  }
  toast(`${n} of ${rows.length} done`);
  setTimeout(() => { if (!document.querySelector(".inbox-row")) location.reload(); }, 400);
}

// Delete ticked rows: unsorted / flagged tasks are deleted (tombstoned), meeting / WhatsApp items skipped.
async function deleteRows(rows) {
  let n = 0;
  const undo = [];
  for (const row of rows) {
    const review = row.dataset.review, kind = row.dataset.kind;
    try {
      if (review && ["meeting_item", "whatsapp_item"].includes(kind)) {
        await api(`/api/reviews/${review}`, { decision: "skip" });
        undo.push(`/api/reviews/${review}/unskip`);
      } else if (review && row.dataset.task || !review) {
        const r = await api(`/api/tasks/${review ? row.dataset.task : row.dataset.ref}/delete`, {});
        if (r.undo) undo.push(r.undo);
      } else continue;
      row.remove();
      n++;
    } catch (err) {
      toast(err.message, true);
    }
  }
  toast(n === rows.length ? `Deleted ${n}` : `Deleted ${n} of ${rows.length}`, false, undo.length ? undo : null);
}

// Unsorted tasks that belong to no project: change their status here; closed ones leave the list.
async function setStatus(rows, status) {
  let n = 0;
  for (const row of rows) {
    if (row.dataset.review) continue;
    try {
      await api(`/api/tasks/${row.dataset.ref}`, { status });
      const sel = row.querySelector("[data-inbox-status]");
      if (sel) sel.value = status;
      if (["done", "archived"].includes(status)) {
        row.style.transition = "opacity .25s";
        row.style.opacity = "0";
        setTimeout(() => row.remove(), 250);
      }
      n++;
    } catch (err) {
      toast(`${row.dataset.ref}: ${err.message}`, true);
    }
  }
  toast(rows.length === 1 ? `${rows[0].dataset.ref}: ${status.replace("_", " ")}` : `${n} of ${rows.length} updated`);
}

function setupInbox(root) {
  const picked = () => [...root.querySelectorAll("[data-inbox-pick]:checked")].map(c => c.closest(".inbox-row"));
  const label = root.querySelector("[data-inbox-picked]");
  const refresh = () => { const n = picked().length; label.textContent = n ? `${n} selected` : "None selected"; };
  root.addEventListener("change", e => {
    const el = e.target;
    if (el.matches("[data-inbox-move]") && el.value) moveTasks([el.closest(".inbox-row")], el.value);
    if (el.matches("[data-inbox-all]")) root.querySelectorAll("[data-inbox-pick]").forEach(c => { c.checked = el.checked; });
    if (el.matches("[data-inbox-pick], [data-inbox-all]")) refresh();
    if (el.matches("[data-inbox-decide]") && el.value) {
      const rows = picked();
      if (!rows.length) { toast("Tick some items first", true); el.value = ""; return; }
      decideRows(rows, el.value).then(refresh);
      el.value = "";
    }
    if (el.matches("[data-inbox-status]")) setStatus([el.closest(".inbox-row")], el.value);
    if (el.matches("[data-inbox-bulk-status]") && el.value) {
      const rows = picked();
      if (!rows.length) { toast("Tick some tasks first", true); el.value = ""; return; }
      setStatus(rows, el.value).then(refresh);
      el.value = "";
    }
    if (el.matches("[data-inbox-bulk]") && el.value) {
      const rows = picked();
      if (!rows.length) { toast("Tick some tasks first", true); el.value = ""; return; }
      moveTasks(rows, el.value);
      el.value = "";
    }
  });
  root.addEventListener("click", e => {
    const del = e.target.closest("[data-inbox-delete]");
    if (del) {
      const rows = picked();
      if (!rows.length) { toast("Tick some items first", true); return; }
      if (!del.dataset.armed) {  // second click confirms
        del.dataset.armed = "1";
        del.querySelector("span").textContent = `Delete ${rows.length}?`;
        setTimeout(() => { delete del.dataset.armed; del.querySelector("span").textContent = "Delete selected"; }, 3000);
        return;
      }
      delete del.dataset.armed;
      del.querySelector("span").textContent = "Delete selected";
      deleteRows(rows).then(refresh);
      return;
    }
    const chip = e.target.closest("[data-inbox-suggestion]");
    if (chip) moveTasks([chip.closest(".inbox-row")], chip.dataset.slug);
    if (e.target.closest("[data-inbox-accept-all]")) {
      const rows = [...root.querySelectorAll("[data-inbox-suggestion]:not(.hidden)")];
      const byProject = {};
      rows.forEach(c => (byProject[c.dataset.slug] ||= []).push(c.closest(".inbox-row")));
      Object.entries(byProject).forEach(([slug, rs]) => moveTasks(rs, slug));
    }
  });
}

document.addEventListener("click", async e => {
  const btn = e.target.closest("[data-inbox-suggest]");
  if (!btn) return;
  const label = btn.querySelector("span");
  btn.disabled = true;
  label.textContent = "Thinking…";
  try {
    const { suggestions } = await api("/api/inbox/suggest");
    let n = 0;
    document.querySelectorAll(".inbox-row").forEach(row => {
      const s = suggestions[row.dataset.ref];
      if (!s) return;
      const opt = row.querySelector(`[data-inbox-move] option[data-key="${s.key}"]`);
      if (!opt) return;
      const chip = row.querySelector("[data-inbox-suggestion]");
      chip.dataset.slug = opt.value;
      chip.querySelector("span").textContent = `→ ${opt.textContent}`;
      chip.title = `${s.reason} (${Math.round(s.confidence * 100)}%). Click to move.`;
      chip.classList.remove("hidden");
      n++;
    });
    document.querySelector("[data-inbox-accept-all]")?.classList.toggle("hidden", !n);
    toast(n ? `${n} suggestions. Click one to move it, or Accept all.` : "No confident suggestions");
  } catch (err) {
    toast(err.message, true);
  } finally {
    btn.disabled = false;
    label.textContent = "Suggest projects";
  }
});

document.addEventListener("DOMContentLoaded", () => document.querySelectorAll(".inbox").forEach(setupInbox));

// -- Subtasks inline (Board cards, List rows): open the panel, tick, add ---------

function subsCount(host) {
  const rows = host.querySelectorAll("[data-subs] .sub-row[data-ref]:not([data-ref=''])");
  const done = [...rows].filter(r => r.classList.contains("done")).length;
  const chip = host.querySelector("[data-subs-toggle]");
  if (!chip) return;
  if (chip.classList.contains("subs-add") && rows.length) {
    chip.classList.remove("subs-add");
    chip.querySelector("svg")?.replaceWith(host.querySelector("template[data-icon]").content.cloneNode(true));
  }
  if (rows.length) chip.querySelector("[data-n]").textContent = `${done}/${rows.length}`;
  chip.classList.toggle("chip-done", rows.length > 0 && done === rows.length);
  chip.title = `${done} of ${rows.length} subtasks done`;
}

document.addEventListener("click", async e => {
  const toggle = e.target.closest("[data-subs-toggle]");
  if (toggle) {
    e.preventDefault();
    const host = toggle.closest("[data-subs-host]");
    const panel = host && host.querySelector("[data-subs]");
    if (!panel) { location.href = `/tasks/${toggle.closest("[data-ref]").dataset.ref}`; return; }
    panel.hidden = !panel.hidden;
    host.classList.toggle("subs-open", !panel.hidden);
    if (!panel.hidden && !panel.querySelector(".sub-row[data-ref]:not([data-ref=''])")) panel.querySelector("input").focus();
    return;
  }
  const check = e.target.closest("[data-sub-check]");
  if (!check) return;
  e.preventDefault();
  const row = check.closest(".sub-row");
  const done = !row.classList.contains("done");
  row.classList.toggle("done", done);
  subsCount(row.closest("[data-subs-host]"));
  try {
    await api(`/api/tasks/${row.dataset.ref}`, { status: done ? "done" : "todo" });
    toast(`${row.dataset.ref} ${done ? "done" : "reopened"}`);
  } catch (err) {
    row.classList.toggle("done", !done);
    subsCount(row.closest("[data-subs-host]"));
    toast(err.message, true);
  }
});

document.addEventListener("submit", async e => {
  const form = e.target.closest("[data-subs-add]");
  if (!form) return;
  e.preventDefault();
  const input = form.querySelector("input");
  const title = input.value.trim();
  if (!title) return;
  const host = form.closest("[data-subs-host]");
  input.disabled = true;
  try {
    const r = await api("/api/tasks", { title, parent: host.dataset.ref });
    const row = form.parentElement.querySelector("template[data-row]").content.firstElementChild.cloneNode(true);
    row.dataset.ref = r.ref;
    const a = row.querySelector("a");
    a.href = `/tasks/${r.ref}`; a.textContent = title; a.title = title;
    form.before(row);
    input.value = "";
    subsCount(host);
    toast(`Added ${r.ref}`);
  } catch (err) {
    toast(err.message, true);
  } finally {
    input.disabled = false;
    input.focus();
  }
});

// -- Tags input: click a suggestion to add it (or remove it if already there) ---

document.addEventListener("click", e => {
  const btn = e.target.closest("[data-tags] [data-tag]");
  if (!btn) return;
  e.preventDefault();
  const input = btn.closest("[data-tags]").querySelector("input[name=tags]");
  const tags = input.value.split(",").map(t => t.trim().replace(/^#/, "")).filter(Boolean);
  const i = tags.findIndex(t => t.toLowerCase() === btn.dataset.tag);
  if (i >= 0) tags.splice(i, 1); else tags.push(btn.dataset.tag);
  input.value = tags.join(", ");
  btn.classList.toggle("chip-tag-on", i < 0);
});

// -- Task page: Assigned to (pick several people; stored as "A/B") -------------

function syncAssignees(box) {
  box.querySelector("input[name=assignee]").value =
    [...box.querySelectorAll("[data-person].chip-tag-on")].map(b => b.dataset.person).join("/");
}

document.addEventListener("click", e => {
  const btn = e.target.closest("[data-assignees] [data-person]");
  if (!btn) return;
  e.preventDefault();
  btn.classList.toggle("chip-tag-on");
  syncAssignees(btn.closest("[data-assignees]"));
});

document.addEventListener("keydown", e => {
  const input = e.target.closest?.("[data-person-new]");
  if (!input || e.key !== "Enter") return;
  e.preventDefault();
  const box = input.closest("[data-assignees]");
  for (const name of input.value.split(/[\/,&]/).map(n => n.trim()).filter(Boolean)) {
    let btn = [...box.querySelectorAll("[data-person]")].find(b => b.dataset.person.toLowerCase() === name.toLowerCase());
    if (!btn) {
      btn = document.createElement("button");
      btn.type = "button"; btn.className = "chip chip-pick"; btn.dataset.person = name; btn.textContent = name;
      input.before(btn);
    }
    btn.classList.add("chip-tag-on");
  }
  input.value = "";
  syncAssignees(box);
});
