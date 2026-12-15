const $ = (id) => document.getElementById(id);
const el = (tag, cls, text) => {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text !== undefined) node.textContent = text;
  return node;
};

const SHORT_LABELS = {
  reference: "Working",
  meaning: "ON vs OFF",
  guardrails: "Guardrails",
  live_is: "Live IS",
  unified: "Now + Past",
  domain: "ROS & Tools",
};

let catalog = null;
let activeChapter = "meaning";  // default to ON vs OFF — most impactful for supervisor demo
let activeMode = "on";          // "on" | "off" | "compare"
let sessionId = null;
let inflight = null;
let pendingCue = null;

function setPill(node, ok, text) {
  node.textContent = text;
  node.classList.remove("ok", "err");
  node.classList.add(ok ? "ok" : "err");
}

function setMode(mode) {
  activeMode = mode;
  document.querySelectorAll(".seg-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.mode === activeMode);
  });
  $("go").textContent = activeMode === "compare" ? "Compare" : "Ask";
}

function renderStatus() {
  $("pill-is").textContent = "Live IS: checking…";
  $("pill-pbeast").textContent = "P-BEAST: checking…";
  fetch("api/status")
    .then((r) => r.json())
    .then((s) => {
      const isOk = Boolean(s.live_is && s.live_is.healthy);
      setPill(
        $("pill-is"),
        isOk,
        isOk
          ? "Live IS: up (" + s.live_is.partitions + ")"
          : "Live IS: down (" + ((s.live_is && s.live_is.detail) || "offline") + ")"
      );

      const pbOk = Boolean(s.pbeast && s.pbeast.healthy);
      setPill(
        $("pill-pbeast"),
        pbOk,
        pbOk
          ? "P-BEAST: up" + (s.pbeast.replay ? " (replay)" : s.pbeast.simulated ? " (sim)" : "")
          : "P-BEAST: down (" + ((s.pbeast && s.pbeast.detail) || "offline") + ")"
      );

      $("pill-model").textContent = s.model || "";
      if (s.default_setup) $("setup").value = s.default_setup;
    })
    .catch(() => {
      setPill($("pill-is"), false, "Live IS: offline");
      setPill($("pill-pbeast"), false, "P-BEAST: offline");
    });
}

function renderPresets() {
  const catRow = $("chapters");
  const chipRow = $("cases");
  catRow.textContent = "";
  chipRow.textContent = "";

  (catalog.chapters || []).forEach((ch) => {
    const label = SHORT_LABELS[ch.id] || ch.label;
    const b = el("button", "cat-btn" + (activeChapter === ch.id ? " active" : ""), label);
    b.type = "button";
    b.title = ch.title;
    b.addEventListener("click", () => {
      activeChapter = ch.id;
      renderPresets();
    });
    catRow.append(b);
  });

  const list = (catalog.cases || []).filter((c) => c.chapter === activeChapter);
  list.forEach((c) => {
    const chip = el("button", "chip", c.title);
    chip.type = "button";
    chip.title = c.question;
    chip.addEventListener("click", () => {
      pendingCue = c;
      setMode(c.recommended_mode || "on");
      $("q").value = c.question;
      $("f").requestSubmit();
    });
    chipRow.append(chip);
  });
}

function renderScoreboard() {
  const kpis = $("kpis");
  kpis.textContent = "";
  (catalog.kpis || []).forEach((k) => {
    const box = el("div", "kpi");
    box.append(el("div", "kpi-val", k.value), el("div", "kpi-lbl", k.label), el("div", "kpi-sub", k.sub));
    kpis.append(box);
  });

  const bars = $("bars");
  bars.textContent = "";
  (catalog.scoreboard || []).forEach((row) => {
    const line = el("div", "bar-row");
    const tracks = el("div", "bar-tracks");

    const tOn = el("div", "track");
    const fOn = el("div", "fill-on");
    fOn.style.width = Math.round((row.on / row.total) * 100) + "%";
    tOn.append(fOn);

    const tOff = el("div", "track");
    const fOff = el("div", "fill-off");
    fOff.style.width = Math.round((row.off / row.total) * 100) + "%";
    tOff.append(fOff);

    tracks.append(tOn, tOff);
    line.append(
      el("div", "bar-lbl", row.label),
      tracks,
      el("div", "bar-num", row.on + " / " + row.off)
    );
    bars.append(line);
  });

  const fails = $("failures");
  fails.textContent = "";
  (catalog.failures || []).forEach((f) => {
    const row = el("div", "fail-row");
    const cols = el("div", "fail-cols");
    cols.append(
      el("div", "fail-off", "Before / OFF: " + f.before),
      el("div", "fail-on", "After / ON: " + f.after)
    );
    row.append(el("div", "fail-title", f.tag + " — " + f.question), cols);
    fails.append(row);
  });
}

function buildToolDrawer(calls) {
  const list = calls || [];
  if (!list.length) return null;
  const det = el("details", "raw-box");
  det.append(el("summary", "", "Show raw tool data (" + list.length + ")"));
  list.forEach((c) => {
    const wrap = el("div", "tool-item");
    const args = Object.entries(c.args || {}).map(([k, v]) => k + "=" + v).join(", ");
    wrap.append(
      el("div", "tool-name", c.tool + "(" + args + ")"),
      el("pre", "", JSON.stringify(c.result, null, 1))
    );
    det.append(wrap);
  });
  return det;
}

function fillPane(container, d, heading) {
  if (heading) {
    const head = el("div", "ab-head");
    head.append(el("span", "", heading), el("span", "mut", d.seconds + " s · " + (d.calls || []).length + " call(s)"));
    container.append(head);
  }
  container.append(el("div", "answer", d.answer));
  (d.warnings || []).forEach((w) => container.append(el("div", "warn", w)));

  const meta = el("div", "meta-line");
  if (!heading) {
    meta.append(el("span", "", (d.meaning === "on" ? "Meaning ON" : "Meaning OFF") + " · " + d.seconds + " s · " + (d.calls || []).length + " call(s)"));
  }
  (d.meaning_tools_used || []).forEach((t) => meta.append(el("span", "tag", t)));
  if (meta.childNodes.length) container.append(meta);

  const drawer = buildToolDrawer(d.calls);
  if (drawer) container.append(drawer);
}

// --- Events ---
document.querySelectorAll(".tab").forEach((btn) => {
  btn.addEventListener("click", () => {
    const target = btn.dataset.view;
    document.querySelectorAll(".tab").forEach((t) => {
      const on = t.dataset.view === target;
      t.classList.toggle("active", on);
      t.setAttribute("aria-selected", on ? "true" : "false");
    });
    $("view-demo").classList.toggle("hidden", target !== "demo");
    $("view-score").classList.toggle("hidden", target !== "score");
  });
});

document.querySelectorAll(".seg-btn").forEach((btn) => {
  btn.addEventListener("click", () => setMode(btn.dataset.mode));
});

$("refresh-status").addEventListener("click", renderStatus);

$("reset").addEventListener("click", () => {
  if (inflight) inflight.abort();
  const prev = sessionId;
  sessionId = null;
  pendingCue = null;
  $("log").textContent = "";
  $("log").append(el("p", "empty", "Cleared. Pick an example above or ask a new question."));
  if (prev) {
    fetch("api/reset", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ session_id: prev }),
    }).catch(() => {});
  }
  $("q").focus();
});

$("cancel").addEventListener("click", () => {
  if (inflight) inflight.abort();
});

$("f").addEventListener("submit", async (e) => {
  e.preventDefault();
  const q = $("q").value.trim();
  if (!q || $("go").disabled) return;

  const cue = pendingCue && pendingCue.question === q ? pendingCue : null;
  pendingCue = null;

  const emptyEl = $("empty");
  if (emptyEl) emptyEl.remove();

  const setup = $("setup").value;
  const mode = activeMode;
  const item = el("article", "item");
  item.append(el("div", "q-line", q));
  if (cue && cue.expected_on) {
    const note = cue.expected_off && mode === "compare"
      ? "Expected — ON: " + cue.expected_on + " | OFF: " + cue.expected_off
      : "Expected: " + cue.expected_on;
    item.append(el("div", "cue", note));
  }

  const loading = el("div", "answer mut", mode === "compare"
    ? "Running Meaning OFF and Meaning ON side by side…"
    : "Working…");
  item.append(loading);
  $("log").prepend(item);

  $("go").disabled = true;
  $("cancel").classList.remove("hidden");
  inflight = new AbortController();

  try {
    if (mode === "compare") {
      const r = await fetch("api/compare", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ question: q, setup }),
        signal: inflight.signal,
      });
      const d = await r.json();
      if (d.error) {
        loading.textContent = d.error;
      } else {
        loading.remove();
        const grid = el("div", "ab-grid");
        const colOff = el("div", "ab-col ab-off");
        const colOn = el("div", "ab-col ab-on");
        fillPane(colOff, d.off, "Meaning Layer OFF");
        fillPane(colOn, d.on, "Meaning Layer ON");
        grid.append(colOff, colOn);
        item.append(grid);
        $("q").value = "";
      }
    } else {
      const payload = { question: q, setup, meaning: mode };
      if (sessionId) payload.session_id = sessionId;
      const r = await fetch("api/ask", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
        signal: inflight.signal,
      });
      const d = await r.json();
      if (d.session_id) sessionId = d.session_id;
      if (d.error) {
        loading.textContent = d.error;
      } else {
        loading.remove();
        fillPane(item, d, "");
        $("q").value = "";
      }
    }
  } catch (err) {
    loading.textContent =
      err && err.name === "AbortError"
        ? "Cancelled."
        : "Cannot reach demo_ui.py — check the terminal.";
  } finally {
    inflight = null;
    $("go").disabled = false;
    $("cancel").classList.add("hidden");
    $("q").focus();
  }
});

// Init
setMode("on");
renderStatus();
fetch("api/demo-catalog")
  .then((r) => r.json())
  .then((data) => {
    catalog = data;
    renderPresets();
    renderScoreboard();
  })
  .catch(() => {});
