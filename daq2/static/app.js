const EX = [
  "Was the ATLAS partition running around 08:00 CERN local time on 20 October 2025?",
  "Which state changes did ATLAS have between 08:00 and 09:00 CERN time on 20 October 2025?",
  "Which run was ATLAS in at 08:30 CERN time on 20 October 2025?",
  "What were the L1 rate and dead time of ATLAS at 08:30 CERN time on 20 October 2025?",
  "Was ATLAS running at 08:00 CET on 20 October 2025?",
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

EX.forEach((example) => {
  const b = el("button", "", example);
  b.type = "button";
  b.addEventListener("click", () => {
    $("q").value = example;
    $("f").requestSubmit();
  });
  $("ex").append(b);
});

fetch("api/status")
  .then((r) => r.json().then((s) => ({ ok: r.ok, s })))
  .then(({ ok, s }) => {
    const st = $("st");
    const msg =
      (s.pbeast ? "P-BEAST reachable. " : "P-BEAST not reachable (" + (s.detail || "error") + "). ") +
      (s.simulated ? "Custom P-BEAST URL in use. " : "") +
      "Model: " + s.model + ".";
    st.textContent = msg;
    if (!ok || !s.pbeast) st.classList.add("degraded");
  })
  .catch(() => {
    const st = $("st");
    st.textContent = "Status check failed: local server unreachable.";
    st.classList.add("degraded");
  });

$("reset").addEventListener("click", async () => {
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

  const it = el("div", "item");
  const a = el("div", "a", "Working…");
  it.append(el("div", "q", q), a);
  $("log").prepend(it);
  $("go").disabled = true;
  $("cancel").classList.remove("hidden");
  inflight = new AbortController();

  try {
    const payload = sessionId ? { question: q, session_id: sessionId } : { question: q };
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
      it.append(el("div", "meta", d.seconds + " s, " + d.calls.length + " tool call(s)"));
      d.calls.forEach((c) => {
        const det = el("details");
        const argStr = Object.entries(c.args || {})
          .map(([k, v]) => k + "=" + v)
          .join(", ");
        det.append(
          el("summary", "", c.tool + "(" + argStr + ")"),
          el("pre", "", JSON.stringify(c.result, null, 1)),
        );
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
