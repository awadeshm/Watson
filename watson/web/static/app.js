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

function toast(msg, isErr) {
  let el = document.querySelector(".toast");
  if (!el) { el = document.createElement("div"); el.className = "toast"; document.body.appendChild(el); }
  el.textContent = msg;
  el.classList.toggle("err", !!isErr);
  el.classList.add("show");
  clearTimeout(el._t);
  el._t = setTimeout(() => el.classList.remove("show"), isErr ? 4000 : 1800);
}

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
    if (!card || e.target.closest("select") || e.button > 0) return;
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

// -- Buttons: data-post="/api/..." data-body='{"decision":"keep"}' ------------

document.addEventListener("click", async e => {
  const btn = e.target.closest("[data-post]");
  if (!btn) return;
  e.preventDefault();
  if (btn.dataset.confirm && btn.dataset.armed !== "1") {
    btn.dataset.armed = "1";
    btn.dataset.label = btn.textContent;
    btn.textContent = btn.dataset.confirm;
    setTimeout(() => { btn.dataset.armed = ""; btn.textContent = btn.dataset.label; }, 3000);
    return;
  }
  btn.disabled = true;
  try {
    const r = await api(btn.dataset.post, JSON.parse(btn.dataset.body || "{}"));
    toast(r.message || "Done");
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
