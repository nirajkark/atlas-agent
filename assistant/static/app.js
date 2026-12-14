const EXAMPLES = [
  { tag: "LIVE", text: "Which partitions are currently running?" },
  { tag: "LIVE", text: "What is the current status of the ATLAS partition?" },
  { tag: "PAST", text: "Was ATLAS running around 08:00 CERN time on 20 October 2025?" },
  { tag: "PAST", text: "What happened to ATLAS on 2 June 2025 between 00:10 and 00:30 CEST?" },
  { tag: "BOTH", text: "Is ATLAS running now, and was it running at 08:00 CERN time on 20 October 2025?" },
];

const $ = (id) => document.getElementById(id);
const el = (tag, cls, text) => {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text !== undefined) node.textContent = text;
  return node;
};

let sessionId = null;
let inflight = null;

function sideBadge(side) {
  if (side === "now") return el("span", "badge badge-now", "LIVE · IS");
  if (side === "past") return el("span", "badge badge-past", "ARCHIVED · P-BEAST");
  return el("span", "badge badge-other", "OTHER");
}

function setPill(node, ok, text) {
  node.textContent = text;
  node.classList.remove("pill-ok", "pill-err");
  node.classList.add(ok ? "pill-ok" : "pill-err");
}

EXAMPLES.forEach((example) => {
  const b = el("button", "");
  b.type = "button";
  const cls = example.tag === "LIVE" ? "badge badge-now" : example.tag === "PAST" ? "badge badge-past" : "badge badge-other";
  b.append(el("span", cls, example.tag), " ", example.text);
  b.addEventListener("click", () => {
    $("q").value = example.text;
    $("f").requestSubmit();
  });
  $("ex").append(b);
});

fetch("api/status")
  .then((r) => r.json())
  .then((s) => {
    const isOk = Boolean(s.live_is && s.live_is.healthy);
    const isExtra = s.live_is && s.live_is.replay ? " [replay]" : "";
    const isMsg = isOk
      ? "Live IS: up (" + s.live_is.partitions + " partitions)" + isExtra
      : "Live IS: down (" + ((s.live_is && s.live_is.detail) || "unreachable") + ")" + isExtra;
    setPill($("pill-is"), isOk, isMsg);

    const pbOk = Boolean(s.pbeast && s.pbeast.healthy);
    const pbMode = s.pbeast && s.pbeast.replay
      ? " [replay]"
      : s.pbeast && s.pbeast.simulated
        ? " [custom URL]"
        : "";
    const pbMsg = pbOk
      ? "P-BEAST: up" + pbMode
      : "P-BEAST: down (" + ((s.pbeast && s.pbeast.detail) || "unreachable") + ")" + pbMode;
    setPill($("pill-pbeast"), pbOk, pbMsg);

    $("pill-model").textContent =
      "Model: " + s.model + " · meaning=" + (s.meaning || "on");
    if (s.default_setup) $("setup").value = s.default_setup;
  })
  .catch(() => {
    setPill($("pill-is"), false, "Live IS: server unreachable");
    setPill($("pill-pbeast"), false, "P-BEAST: server unreachable");
  });

$("reset").addEventListener("click", () => {
  if (inflight) inflight.abort();
  const prev = sessionId;
  sessionId = null;
  $("log").textContent = "";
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

  const setup = $("setup").value;
  const it = el("div", "item");
  const a = el("div", "a", "Working…");
  it.append(el("div", "q", q), a);
  $("log").prepend(it);
  $("go").disabled = true;
  $("cancel").classList.remove("hidden");
  inflight = new AbortController();

  try {
    const payload = { question: q, setup };
    if (sessionId) payload.session_id = sessionId;
    const r = await fetch("api/ask", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
      signal: inflight.signal,
    });
    const d = await r.json();
    if (d.session_id) sessionId = d.session_id;
    a.textContent = d.error || d.answer;
    if (!d.error) {
      const warnings = Array.isArray(d.warnings) ? d.warnings : [];
      warnings.forEach((w) => it.append(el("div", "warn", w)));

      const meta = el("div", "meta");
      meta.append(
        el("span", "", d.seconds + " s · " + d.calls.length + " tool call(s) · setup=" + d.setup + " (" + d.bound_tools + " bound)")
      );
      (d.sides || []).forEach((s) => meta.append(sideBadge(s)));
      it.append(meta);

      d.calls.forEach((c) => {
        const det = el("details");
        const sum = el("summary");
        const argStr = Object.entries(c.args || {})
          .map(([k, v]) => k + "=" + v)
          .join(", ");
        sum.append(sideBadge(c.side), el("span", "", c.tool + "(" + argStr + ")"));
        det.append(sum, el("pre", "", JSON.stringify(c.result, null, 1)));
        it.append(det);
      });
      $("q").value = "";
    }
  } catch (err) {
    a.textContent =
      err && err.name === "AbortError"
        ? "Request cancelled."
        : "The local server did not answer. Is ui.py still running?";
  } finally {
    inflight = null;
    $("go").disabled = false;
    $("cancel").classList.add("hidden");
    $("q").focus();
  }
});
