const $ = (id) => document.getElementById(id);
const el = (tag, cls, text) => {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text !== undefined) node.textContent = text;
  return node;
};

let catalog = null;
let activeChapter = "all";
let activeMode = "on";          // "on" | "off" | "compare"
let sessionId = null;
let inflight = null;
let pendingCue = null;          // curated case metadata for next run

function routeBadge(route) {
  if (route === "now") return el("span", "badge badge-now", "LIVE · IS");
  if (route === "past") return el("span", "badge badge-past", "ARCHIVED · P-BEAST");
  if (route === "both") return el("span", "badge badge-both", "LIVE + ARCHIVED");
  if (route === "guardrail") return el("span", "badge badge-guard", "GUARDRAIL");
  return el("span", "badge badge-other", "OTHER");
}

function setPill(node, ok, text) {
  node.textContent = text;
  node.classList.remove("pill-ok", "pill-err");
  node.classList.add(ok ? "pill-ok" : "pill-err");
}

function updateModeButtons() {
  document.querySelectorAll(".seg-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.mode === activeMode);
  });
  const go = $("go");
  if (activeMode === "compare") go.textContent = "Compare ON vs OFF";
  else if (activeMode === "off") go.textContent = "Ask (Meaning OFF)";
  else go.textContent = "Ask (Meaning ON)";
}

function setMode(mode) {
  activeMode = mode;
  updateModeButtons();
}

function renderStatus() {
  $("pill-is").textContent = "Live IS (Webis): checking…";
  $("pill-pbeast").textContent = "P-BEAST (Archive): checking…";
  fetch("api/status")
    .then((r) => r.json())
    .then((s) => {
      const isOk = Boolean(s.live_is && s.live_is.healthy);
      const isMode = s.live_is && s.live_is.replay ? " [replay]" : " [SSH tunnel]";
      setPill(
        $("pill-is"),
        isOk,
        isOk
          ? "Live IS: up (" + s.live_is.partitions + " partitions)" + isMode
          : "Live IS: down (" + ((s.live_is && s.live_is.detail) || "unreachable") + ")" + isMode
      );

      const pbOk = Boolean(s.pbeast && s.pbeast.healthy);
      const pbMode = s.pbeast && s.pbeast.replay
        ? " [replay]"
        : s.pbeast && s.pbeast.simulated
          ? " [simulator]"
          : " [eduVPN]";
      setPill(
        $("pill-pbeast"),
        pbOk,
        pbOk
          ? "P-BEAST: up" + pbMode
          : "P-BEAST: down (" + ((s.pbeast && s.pbeast.detail) || "unreachable") + ")" + pbMode
      );

      $("pill-model").textContent =
        "Model: " + s.model + " · ON=" + (s.tools_on || 44) + " / OFF=" + ((s.tools_on || 44) - (s.meaning_tool_count || 9)) + " tools";
      if (s.default_setup) $("setup").value = s.default_setup;
    })
    .catch(() => {
      setPill($("pill-is"), false, "Live IS: demo_ui unreachable");
      setPill($("pill-pbeast"), false, "P-BEAST: demo_ui unreachable");
    });
}

function renderChapters() {
  const bar = $("chapters");
  bar.textContent = "";
  const allBtn = el("button", "ch-btn" + (activeChapter === "all" ? " active" : ""), "All");
  allBtn.type = "button";
  allBtn.addEventListener("click", () => {
    activeChapter = "all";
    renderChapters();
    renderCases();
  });
  bar.append(allBtn);

  (catalog.chapters || []).forEach((ch) => {
    const b = el("button", "ch-btn" + (activeChapter === ch.id ? " active" : ""), ch.label);
    b.type = "button";
    b.title = ch.title;
    b.addEventListener("click", () => {
      activeChapter = ch.id;
      renderChapters();
      renderCases();
    });
    bar.append(b);
  });
}

function renderCases() {
  const list = $("cases");
  list.textContent = "";
  const filtered = (catalog.cases || []).filter(
    (c) => activeChapter === "all" || c.chapter === activeChapter
  );
  $("case-count").textContent = filtered.length + " case(s)";

  filtered.forEach((c) => {
    const card = el("button", "case-card");
    card.type = "button";
    const top = el("div", "case-card-top");
    top.append(routeBadge(c.route));
    if (c.recommended_mode === "compare") {
      top.append(el("span", "badge badge-meaning", "A/B COMPARE"));
    }
    card.append(top, el("div", "case-title", c.title), el("div", "case-cue", c.what_to_watch));
    card.addEventListener("click", () => {
      pendingCue = c;
      setMode(c.recommended_mode || "on");
      $("q").value = c.question;
      $("f").requestSubmit();
    });
    list.append(card);
  });
}

function renderScoreboard() {
  const kpiWrap = $("kpis");
  kpiWrap.textContent = "";
  (catalog.kpis || []).forEach((k) => {
    const c = el("div", "kpi-card");
    c.append(el("div", "kpi-val", k.value), el("div", "kpi-lbl", k.label), el("div", "kpi-sub", k.sub));
    kpiWrap.append(c);
  });

  const bars = $("bars");
  bars.textContent = "";
  (catalog.scoreboard || []).forEach((row) => {
    const wrap = el("div", "bar-row");
    const pctOn = Math.round((row.on / row.total) * 100);
    const pctOff = Math.round((row.off / row.total) * 100);

    const tracks = el("div", "bar-tracks");
    const tOn = el("div", "bar-track");
    const fOn = el("div", "bar-fill-on");
    fOn.style.width = pctOn + "%";
    tOn.append(fOn);

    const tOff = el("div", "bar-track");
    const fOff = el("div", "bar-fill-off");
    fOff.style.width = pctOff + "%";
    tOff.append(fOff);

    tracks.append(tOn, tOff);
    wrap.append(
      el("div", "bar-lbl", row.label),
      tracks,
      el("div", "bar-nums", row.on + " / " + row.off),
      el("div", "bar-note", row.note)
    );
    bars.append(wrap);
  });

  const fg = $("failures");
  fg.textContent = "";
  (catalog.failures || []).forEach((f) => {
    const card = el("div", "fail-card");
    const pair = el("div", "fail-pair");
    pair.append(
      el("div", "fail-before", "BEFORE: " + f.before),
      el("div", "fail-after", "AFTER: " + f.after)
    );
    card.append(
      el("span", "badge badge-meaning", f.tag),
      el("div", "fail-q", f.question),
      pair,
      el("div", "fail-impact", f.impact)
    );
    fg.append(card);
  });
}

function buildCueBox(cue) {
  if (!cue) return null;
  const box = el("div", "cue-box");
  if (cue.expected_on) {
    const p1 = el("div");
    p1.append(el("b", "", "Expected (ON): "), cue.expected_on);
    box.append(p1);
  }
  if (cue.expected_off) {
    const p2 = el("div");
    p2.append(el("b", "", "Expected (OFF): "), cue.expected_off);
    box.append(p2);
  }
  if (cue.what_to_watch) {
    const p3 = el("div");
    p3.append(el("b", "", "What to watch: "), cue.what_to_watch);
    box.append(p3);
  }
  return box;
}

function appendToolDetails(container, calls) {
  (calls || []).forEach((c) => {
    const det = el("details");
    const sum = el("summary");
    const argStr = Object.entries(c.args || {})
      .map(([k, v]) => k + "=" + v)
      .join(", ");
    sum.append(routeBadge(c.side));
    if (c.is_meaning_tool) sum.append(el("span", "badge badge-meaning", "MEANING"));
    sum.append(el("span", "", c.tool + "(" + argStr + ")"));
    det.append(sum, el("pre", "", JSON.stringify(c.result, null, 1)));
    container.append(det);
  });
}

function renderResultPane(container, d, titleText) {
  if (titleText) {
    const head = el("div", "ab-title");
    head.append(
      el("span", "", titleText),
      el("span", "badge " + (d.meaning === "on" ? "badge-on" : "badge-off"),
         d.bound_tools + " tools · " + d.seconds + " s")
    );
    container.append(head);
  }
  container.append(el("div", "a", d.answer));

  (d.warnings || []).forEach((w) => container.append(el("div", "warn", w)));

  const meta = el("div", "meta");
  meta.append(el("span", "", (d.calls || []).length + " tool call(s) · setup=" + d.setup));
  (d.sides || []).forEach((s) => meta.append(routeBadge(s)));
  (d.meaning_tools_used || []).forEach((t) => meta.append(el("span", "badge badge-meaning", t)));
  container.append(meta);

  appendToolDetails(container, d.calls);
}

// --- Event wiring ---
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

$("toggle-side").addEventListener("click", () => {
  const ws = $("view-demo");
  const hidden = ws.classList.toggle("no-side");
  $("toggle-side").textContent = hidden ? "Show script" : "Hide script";
});

$("refresh-status").addEventListener("click", renderStatus);

$("reset").addEventListener("click", () => {
  if (inflight) inflight.abort();
  const prev = sessionId;
  sessionId = null;
  pendingCue = null;
  $("log").textContent = "";
  const empty = el("div", "empty-state", "Log cleared. Pick any case from the Demo Script or ask a custom question.");
  $("log").append(empty);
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
  const item = el("div", "item");
  const qHead = el("div", "q-head");
  qHead.append(
    el("div", "q", q),
    el("span", "badge " + (mode === "compare" ? "badge-meaning" : mode === "off" ? "badge-off" : "badge-on"),
       mode === "compare" ? "SIDE-BY-SIDE ON vs OFF" : mode === "off" ? "MEANING OFF" : "MEANING ON")
  );
  item.append(qHead);
  const cueBox = buildCueBox(cue);
  if (cueBox) item.append(cueBox);

  const statusLine = el("div", "a", mode === "compare"
    ? "Running Meaning Layer OFF (35 tools) and ON (44 tools) in parallel…"
    : "Working…");
  item.append(statusLine);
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
        statusLine.textContent = d.error;
      } else {
        statusLine.remove();
        const diffBar = el("div", "diff-bar");
        const used = (d.diff && d.diff.meaning_tools_used) || [];
        diffBar.append(
          el("strong", "", "A/B Summary:"),
          el("span", "", "Bound tools: " + d.off.bound_tools + " (OFF) vs " + d.on.bound_tools + " (ON)"),
          el("span", "", "· Calls: " + d.diff.calls_off + " vs " + d.diff.calls_on)
        );
        if (used.length) {
          diffBar.append(el("span", "", "· Meaning tools activated:"));
          used.forEach((t) => diffBar.append(el("span", "badge badge-meaning", t)));
        } else {
          diffBar.append(el("span", "mut", "· No meaning-layer tool needed for this query"));
        }
        item.append(diffBar);

        const grid = el("div", "ab-grid");
        const paneOff = el("div", "ab-pane ab-off");
        const paneOn = el("div", "ab-pane ab-on");
        renderResultPane(paneOff, d.off, "Meaning Layer OFF (Stage 2)");
        renderResultPane(paneOn, d.on, "Meaning Layer ON (Stage 3+)");
        grid.append(paneOff, paneOn);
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
        statusLine.textContent = d.error;
      } else {
        statusLine.remove();
        renderResultPane(item, d, "");
        $("q").value = "";
      }
    }
  } catch (err) {
    statusLine.textContent =
      err && err.name === "AbortError"
        ? "Request cancelled."
        : "The local server did not answer. Is demo_ui.py still running?";
  } finally {
    inflight = null;
    $("go").disabled = false;
    $("cancel").classList.add("hidden");
    $("q").focus();
  }
});

// Init
updateModeButtons();
renderStatus();
fetch("api/demo-catalog")
  .then((r) => r.json())
  .then((data) => {
    catalog = data;
    renderChapters();
    renderCases();
    renderScoreboard();
  })
  .catch(() => {
    $("cases").textContent = "Failed to load demo catalog.";
  });
