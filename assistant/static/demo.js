const $ = (id) => document.getElementById(id);
const el = (tag, cls, text) => {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text !== undefined) node.textContent = text;
  return node;
};

// Live demo groups (Live IS first since P-BEAST testbed is currently 503)
const LIVE_GROUPS = [
  { id: "live_is", label: "Live IS (now_*)" },
  { id: "guardrails", label: "Guardrails & Safety" },
  { id: "domain", label: "Glossary & ROS" },
  { id: "unified", label: "Now + Past" },
  { id: "reference", label: "P-BEAST (when up)" },
];

let catalog = null;
let activeGroup = "live_is";
let activeRecId = "rec-e4-taking";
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

function switchTab(target) {
  document.querySelectorAll(".tab").forEach((t) => {
    const on = t.dataset.view === target;
    t.classList.toggle("active", on);
    t.setAttribute("aria-selected", on ? "true" : "false");
  });
  $("view-live").classList.toggle("hidden", target !== "live");
  $("view-recorded").classList.toggle("hidden", target !== "recorded");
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
          ? "Live IS: connected (" + s.live_is.partitions + " partitions)"
          : "Live IS: disconnected (" + ((s.live_is && s.live_is.detail) || "check SSH tunnel") + ")"
      );

      const pbOk = Boolean(s.pbeast && s.pbeast.healthy);
      setPill(
        $("pill-pbeast"),
        pbOk,
        pbOk
          ? "P-BEAST: connected" + (s.pbeast.replay ? " (replay)" : s.pbeast.simulated ? " (sim)" : "")
          : "P-BEAST: down on CERN (use ON vs OFF tab)"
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

  LIVE_GROUPS.forEach((g) => {
    const b = el("button", "cat-btn" + (activeGroup === g.id ? " active" : ""), g.label);
    b.type = "button";
    b.addEventListener("click", () => {
      activeGroup = g.id;
      renderPresets();
    });
    catRow.append(b);
  });

  const list = (catalog.cases || []).filter((c) => c.chapter === activeGroup);
  list.forEach((c) => {
    const chip = el("button", "chip", c.title);
    chip.type = "button";
    chip.title = c.question;
    chip.addEventListener("click", () => {
      pendingCue = c;
      $("q").value = c.question;
      $("f").requestSubmit();
    });
    chipRow.append(chip);
  });
}

function renderRecordedCard(rec) {
  const card = el("article", "rec-card");
  const top = el("div", "rec-top");
  top.append(
    el("span", "tag", rec.case + " · " + rec.category),
    el("span", "mut", rec.title)
  );
  card.append(top, el("div", "q-line", rec.question));

  const grid = el("div", "ab-grid");

  // Left: Meaning Layer OFF
  const colOff = el("div", "ab-col ab-off");
  const headOff = el("div", "ab-head");
  headOff.append(el("span", "", "Meaning Layer OFF (35 tools)"), el("span", "pill-fail", "FAILED"));
  colOff.append(
    headOff,
    el("div", "meta-line", "Tools called: " + (rec.off_tools || []).join(", ")),
    el("div", "rec-quote", rec.off_answer),
    el("div", "verdict-fail", rec.off_verdict)
  );

  // Right: Meaning Layer ON
  const colOn = el("div", "ab-col ab-on");
  const headOn = el("div", "ab-head");
  headOn.append(el("span", "", "Meaning Layer ON (44 tools)"), el("span", "pill-pass", "PASSED"));
  colOn.append(
    headOn,
    el("div", "meta-line", "Tools called: " + (rec.on_tools || []).join(", ")),
    el("div", "rec-quote", rec.on_answer),
    el("div", "verdict-pass", rec.on_verdict)
  );

  grid.append(colOff, colOn);
  card.append(grid);

  if (rec.explanation) {
    const exp = el("div", "rec-explain");
    exp.append(el("strong", "", "Why this matters: "), document.createTextNode(rec.explanation));
    card.append(exp);
  }

  const foot = el("div", "rec-foot");
  foot.append(el("span", "", "Source: " + rec.source_log));
  const tryBtn = el("button", "link-btn", "Try live (if P-BEAST is up) →");
  tryBtn.type = "button";
  tryBtn.addEventListener("click", () => {
    switchTab("live");
    setMode("compare");
    $("q").value = rec.question;
    $("f").requestSubmit();
  });
  foot.append(tryBtn);
  card.append(foot);
  return card;
}

function renderRecordedView() {
  const recs = catalog.recorded_comparisons || [];
  const tabs = $("rec-tabs");
  const stage = $("rec-stage");
  tabs.textContent = "";
  stage.textContent = "";

  recs.forEach((r) => {
    const b = el("button", "cat-btn" + (activeRecId === r.id ? " active" : ""), r.case + " · " + r.title);
    b.type = "button";
    b.addEventListener("click", () => {
      activeRecId = r.id;
      renderRecordedView();
    });
    tabs.append(b);
  });

  const allBtn = el("button", "cat-btn" + (activeRecId === "all" ? " active" : ""), "Show all (" + recs.length + ")");
  allBtn.type = "button";
  allBtn.addEventListener("click", () => {
    activeRecId = "all";
    renderRecordedView();
  });
  tabs.append(allBtn);

  const shown = activeRecId === "all" ? recs : recs.filter((r) => r.id === activeRecId);
  shown.forEach((r) => stage.append(renderRecordedCard(r)));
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
}

function appendInline(parent, text) {
  // Safe inline markdown: `code`, **bold**, *italic* (pure DOM nodes).
  const re = /(`[^`]+`|\*\*[^*\n]+\*\*|\*[^*\n]+\*)/g;
  let last = 0;
  let m;
  while ((m = re.exec(text)) !== null) {
    if (m.index > last) parent.append(document.createTextNode(text.slice(last, m.index)));
    const tok = m[0];
    if (tok.startsWith("`")) {
      parent.append(el("code", "", tok.slice(1, -1)));
    } else if (tok.startsWith("**")) {
      parent.append(el("strong", "", tok.slice(2, -2)));
    } else {
      parent.append(el("em", "", tok.slice(1, -1)));
    }
    last = re.lastIndex;
  }
  if (last < text.length) parent.append(document.createTextNode(text.slice(last)));
}

function renderMarkdown(text, cls) {
  const box = el("div", cls || "answer");
  const lines = String(text || "").replace(/\r\n/g, "\n").split("\n");
  let i = 0;

  while (i < lines.length) {
    const raw = lines[i];
    const line = raw.trim();
    if (!line) {
      i++;
      continue;
    }

    // Markdown table: | a | b | followed by | --- | --- |
    if (line.startsWith("|") && i + 1 < lines.length && /^\|[\s:-]+(\|[\s:-]+)+\|?$/.test(lines[i + 1].trim())) {
      const parseRow = (s) => s.trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map((c) => c.trim());
      const table = el("table", "md-table");
      const thead = el("thead");
      const htr = el("tr");
      parseRow(line).forEach((c) => {
        const th = el("th");
        appendInline(th, c);
        htr.append(th);
      });
      thead.append(htr);
      table.append(thead);
      i += 2;
      const tbody = el("tbody");
      while (i < lines.length && lines[i].trim().startsWith("|")) {
        const tr = el("tr");
        parseRow(lines[i]).forEach((c) => {
          const td = el("td");
          appendInline(td, c);
          tr.append(td);
        });
        tbody.append(tr);
        i++;
      }
      table.append(tbody);
      box.append(table);
      continue;
    }

    // Headings (#, ##, ###)
    const hm = line.match(/^#{1,4}\s+(.+)$/);
    if (hm) {
      const h = el("div", "md-head");
      appendInline(h, hm[1]);
      box.append(h);
      i++;
      continue;
    }

    // Unordered list (-, *, •)
    if (/^[-*•]\s+/.test(line)) {
      const ul = el("ul", "md-list");
      while (i < lines.length && /^[-*•]\s+/.test(lines[i].trim())) {
        const li = el("li");
        appendInline(li, lines[i].trim().replace(/^[-*•]\s+/, ""));
        ul.append(li);
        i++;
      }
      box.append(ul);
      continue;
    }

    // Ordered list (1. ...)
    if (/^\d+\.\s+/.test(line)) {
      const ol = el("ol", "md-list");
      while (i < lines.length && /^\d+\.\s+/.test(lines[i].trim())) {
        const li = el("li");
        appendInline(li, lines[i].trim().replace(/^\d+\.\s+/, ""));
        ol.append(li);
        i++;
      }
      box.append(ol);
      continue;
    }

    // Paragraph (join consecutive plain lines until blank/list/heading/table)
    const p = el("p");
    let first = true;
    while (
      i < lines.length &&
      lines[i].trim() &&
      !/^#{1,4}\s+/.test(lines[i].trim()) &&
      !/^[-*•]\s+/.test(lines[i].trim()) &&
      !/^\d+\.\s+/.test(lines[i].trim()) &&
      !lines[i].trim().startsWith("|")
    ) {
      if (!first) p.append(el("br"));
      appendInline(p, lines[i].trim());
      first = false;
      i++;
    }
    box.append(p);
  }
  return box;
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
  const warnSet = new Set(d.warnings || []);
  const cleanAnswer = warnSet.size
    ? (d.answer || "")
        .split("\n")
        .filter((line) => !warnSet.has(line.trim()))
        .join("\n")
        .trim()
    : d.answer;
  container.append(renderMarkdown(cleanAnswer, "answer"));
  (d.warnings || []).forEach((w) => container.append(el("div", "warn", w)));

  const meta = el("div", "meta-line");
  (d.sides || []).forEach((s) => {
    if (s === "now") meta.append(el("span", "tag tag-live", "Source: Live IS"));
    else if (s === "past") meta.append(el("span", "tag tag-past", "Source: Archived P-BEAST"));
  });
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
  btn.addEventListener("click", () => switchTab(btn.dataset.view));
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
  $("log").append(el("p", "empty", "Cleared. Pick a Live IS or Guardrail example above, or ask a custom question."));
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
    item.append(el("div", "cue", "Expected: " + cue.expected_on));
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
    renderRecordedView();
    renderScoreboard();
  })
  .catch(() => {});
