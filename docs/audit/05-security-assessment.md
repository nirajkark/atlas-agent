# 05 — Security Assessment

> **Audited Commit:** `8d27b4f` (`suyash`)  
> **Trust Model:** Read-only MCP servers + LLM agents running on operator workstations/CERN VMs against live Webis (`127.0.0.1:8080` tunnel), CERN P-BEAST (`https://vm-atlas-tdaq-cc.cern.ch`), and CERN AI Gateway (`https://aigw.cern.ch/v1`).  
> **Secret Hygiene Check:** `daq1/.env` was never read during this audit; zero tokens or credentials appear in this report.

---

## 1. Threat Surface Overview

Even though `atlas-agent` has **no write/control endpoints** against ATLAS TDAQ, it sits at a sensitive trust boundary:
1. **LLM → MCP Tool Arguments:** User text or indirect prompt injections influence tool parameters (`partition`, `server`, `obj`, `metric`, `series_id`, timestamps).
2. **External Telemetry → LLM Context:** Live IS objects, ERS/RC `errorReasons`, `badChildren`, `StopWhileBeamInfo`, and LHC operator comments are untrusted external strings fed directly into the LLM prompt.
3. **Browser → Local Web UI (`127.0.0.1:8765`):** Any webpage open in the shifter's browser can attempt cross-site requests to `http://127.0.0.1:8765/api/ask` unless origin/CSRF protections block it.
4. **Local Credentials & Public Git Repository:** `AIGW_API_KEY` (LiteLLM key), optional authenticated `PBEAST_URL`, CERN CA trust store, and personal CERN usernames.

---

## 2. Verified Security Vulnerabilities

| ID | Vulnerability | Severity | Location | Exploit / Failure Mechanism |
| :--- | :--- | :---: | :--- | :--- |
| **ISS-005** | URL Path Traversal & Segment Injection | **High** | `daq1/webis.py:31-33,72-73,93-100` | `_url(path)` encodes with `safe="/:.-_"`, preserving `/` and `..` inside `partition`/`server`/`obj` (e.g., `partition="../../other_endpoint"`). |
| **ISS-006** | Regex Injection, Cross-Partition Read & ReDoS | **High** | `daq2/pbeast.py:107-121,127-141`, `daq2/replay.py:98-102` | `series_id()` allows regex metacharacters (`.*`, `\|`, `(a+)+`) in `partition`/`cls`/`attribute`; `regexp=True` matches across partitions; `replay.py` runs unguarded `re.compile()` causing uncaught `re.PatternError` or catastrophic backtracking CPU DoS. |
| **ISS-007** | Indirect Prompt Injection via Telemetry & `conclusion` Hijack | **High** | `daq1/agent.py:52`, `daq2/agent.py:57`, `daq2/server.py:587,950-954`, `daq2/timeline.py:156-162,212` | System prompt orders LLM to lead **verbatim** with `conclusion`, while untrusted IS/error/LHC strings are interpolated into `conclusion` (and raw IS attributes named `"conclusion"` collide with envelope keys). `_lhc_text` only strips lowercase `<br>`. |
| **ISS-008** | Broken `.env` Parser Loads Commented Keys | **High** | `common/tdaq_common/keys.py:15`, `daq1/probe_llm.py:14` | `.split()` splits on whitespace, parsing `# AIGW_API_KEY=dummy` as a live credential and retaining literal quotes around quoted values. |
| **ISS-023** | Localhost Web UI Hardening Gaps (CSP / CSRF / Body DoS) | **High** | `daq2/ui.py:45-70`, `daq2/ui.html` | CSP allows `'unsafe-inline'` for script+style; missing `X-Content-Type-Options: nosniff`, `Referrer-Policy`, and `Origin`/`Sec-Fetch-Site` check; no request body byte cap before `await request.json()`. |
| **ISS-026** | Local Simulator Single-Threaded Slowloris DoS | **High** | `daq2/sim_pbeast.py:33-56` | Single-threaded `HTTPServer` without socket timeout deadlocks permanently on a single stalled TCP connection; unhandled `KeyError`/`ValueError` crashes handler. |
| **ISS-027** | Personal CERN Username Leaked in Public Repo | **High** | `README.md:102`, `daq1/README.md`, `docs/DAQ-Projects-Architecture-Guide.md` | Hardcodes personal CERN login `<personal-cern-login>` despite `plan/analysis.md:118` forbidding user logins in public docs. |
| **ISS-030** | Shell Unquoted IPC Ref & Unanchored `pkill -f` | **Medium** | `daq1/vm/partition.sh:20,36,45` | Unquoted `TDAQ_IPC_INIT_REF`; unanchored `pkill -f "webis_server.server -p $LOCAL_WEBIS_PORT"` can kill production/other Webis processes matching the port substring (e.g., `808` matching `8080`). |
| **ISS-032** | Potential Basic-Auth Secret Leak in `PBeastError.source` | **Medium** | `daq2/pbeast.py:25,61-72` | Raw `PBEAST_URL` (if configured with `https://user:pass@host`) is returned verbatim in `PBeastError.source` → MCP tool JSON → LLM answer & JSONL traces. |

---

## 3. Cryptographic & TLS Posture (Verified)

- **CERN CA Pinning (`daq2/certs/cern-ca.pem`):** Verified via OpenSSL inspection to contain **2 certificates** (`CERN Certification Authority` + `CERN Root Certification Authority 2`), valid from **Mar 29 2022** to **Mar 29 2032**.
- **Strength:** TLS verification is enabled by default in `pbeast.py` (no `verify=False` anywhere in source), and `PBEAST_CA_BUNDLE` allows safe override without disabling verification.
- **Residual Gap:** `pbeast.py:25` does not reject non-`https://` schemes when connecting to non-loopback hosts, and `pbeast.py:65` treats all redirects (`301`/`308`) as `auth_required` without inspecting `Location`.
- **Webis (`daq1/webis.py`):** Plain HTTP to `127.0.0.1:8080` is acceptable *only* over the documented SSH tunnel; `webis.py` should warn or reject non-loopback `http://` URLs unless explicitly overridden.

---

## 4. Prioritized Security Mitigations

1. **Immediate (Priority 0):**
   - Segment-by-segment URL encoding + traversal rejection in `daq1/webis.py` (`ISS-005`).
   - Strict identifier validation + `re.escape()` + safe `re.error` handling in `daq2/pbeast.py` & `daq2/replay.py` (`ISS-006`).
   - Line-based `.env` parser in `common/tdaq_common/keys.py` and deletion of duplicate in `daq1/probe_llm.py` (`ISS-008`).
   - Scrub `<personal-cern-login>` → `<username>` from public documentation (`ISS-027`).
2. **Short-Term (Priority 1):**
   - Sanitize external IS/error/LHC text (`html.unescape` + tag/control-char stripping + length bounds), separate raw telemetry text from template-generated `conclusion`, and namespace `read_is_object` attributes under `"attributes"` (`ISS-007`).
   - Harden `daq2/ui.py` & `ui.html`: drop `'unsafe-inline'` via external static `/app.js` & `/app.css` (or per-request nonce), add `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, strict `Origin`/`Sec-Fetch-Site` validation for `POST /api/ask`, and a 32 KB body cap (`ISS-023`).
   - Strip URL userinfo before recording `source` in `PBeastError` (`ISS-032`).
   - Fix `daq1/vm/partition.sh` quoting and switch from `pkill -f` to PID-file tracking (`ISS-030`).
3. **Hardening Verification:**
   - Add automated adversarial unit tests covering `../../` traversal, `ATLAS|initial` regex injection, `[unclosed` + `(a+)+$` ReDoS, `# AIGW_API_KEY=bad` `.env` comments, injected `"conclusion"` IS attributes, cross-origin `POST /api/ask` rejection, and basic-auth URL redaction.

---

## 5. Explicitly Unverified / Out-of-Scope Security Areas
- **Live CERN network / SSO / AI Gateway IAM controls:** Not probed (strictly offline audit).
- **Container / OS / VM hardening & secret-manager deployment:** Deferred per user scope (Section I).
- **Transitive dependency CVE scanning (`pip-audit` / OSV):** Not executed online due to offline audit posture; recommended once network scanning is run after unifying `uv.lock` (`ISS-025`).
