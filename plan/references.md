# References for the paper

Sources found while designing the assistant, with what each says and how we used it.
BibTeX entries are in `references.bib` (same keys). Entries marked **(verify)** have details
we have not checked in the original yet (authors, title or venue): check before citing.

## Stage 4, step 2: choosing current or archived data (13 December 2026)

### Tool choice and routing
- **[langchain-router]** LangChain documentation, "Router" multi-agent pattern.
  https://docs.langchain.com/oss/python/langchain/multi-agent/router
  A small classifier sends the question to specialist agents (`Command`, `Send`).
  *Used:* this is Setup B/C in Stage 4. Setup A (one agent with all tools) is LangChain's own
  advice when routing only means choosing a tool:
  https://forum.langchain.com/t/design-of-supervisor-node-in-langraph-which-do-correct-routing-of-user-query/2906
- **[semantic-router]** Aurelio Labs, *semantic-router* (Python library, version 1.4.0 used).
  https://github.com/aurelio-labs/semantic-router
  Routes a question to the route whose example questions it is closest to, using embeddings.
  *Used:* compared with our word rules for reading "now / past / both": word rules 30/30 and
  320/320, semantic-router 18/30 and 318/320 (`assistant/bench/semantic.py`). It matches by
  topic, while our routes depend on time words.
- **[fastembed]** Qdrant, *FastEmbed*, model BAAI/bge-small-en-v1.5 (local encoder for
  semantic-router). https://github.com/qdrant/fastembed

### Time in questions
- **[timeq-2603.16544]** arXiv 2603.16544 (2026) **(verify title and authors)**.
  https://arxiv.org/html/2603.16544v1
  Labels questions as current, historical or timeless with an LLM; reports that the labels are
  biased by year. *Used:* related work for classifying a question as now or past.
- **[evergreen-emnlp2025]** EMNLP 2025 main, paper 434, on evergreen vs mutable questions and a
  small classifier for them **(verify title and authors)**.
  https://aclanthology.org/anthology-files/pdf/emnlp/2025.emnlp-main.434.pdf
- **[sutime]** Chang and Manning, *SUTime: A library for recognizing and normalizing time
  expressions*, LREC 2012. https://nlp.stanford.edu/software/sutime.html
  *Used:* the existing tool for finding time expressions; a possible replacement for our date
  patterns.
- **[ctparse]** *ctparse*, rule-based Python parser for time expressions (similar to Duckling).
  https://pypi.org/project/ctparse/

### Checking answers (output rails)
- **[nemo-guardrails]** NVIDIA, *NeMo Guardrails*, with the Guardrails AI integration.
  https://docs.nvidia.com/nemo/guardrails/latest/configure-guardrails/guardrail-catalog/third-party/guardrails-ai
  Frameworks that check model output before it is shown.
  *Used:* our "[Check: ...]" notes are output rails in this sense; we keep our own rules
  because they encode ATLAS knowledge (the archive lags), which no library has.
- **[guardrails-ai]** *Guardrails AI*. https://github.com/guardrails-ai/guardrails

### Measuring tool choice
- **[deepeval-toolcorrectness]** Confident AI, *DeepEval*, ToolCorrectnessMetric.
  https://deepeval.com/docs/metrics-tool-correctness
  Score = correctly used tools / tools called; default threshold 0.5.
  *Used:* reported for our routing run (0.80). Finding: the denominator is the calls made, so a
  question that needs both halves but read one still scores 1.0.
- **[pydantic-evals]** Pydantic, *Pydantic Evals*, ToolCorrectness evaluator.
  https://pydantic.dev/docs/ai/evals/evaluators/agentic/
  Pass/fail: every expected tool called; extra calls fail unless `allow_extra`.
  *Used:* reported for our routing run (strict 0.63, extras allowed 0.93).

## Stage 4, step 3: recording current values (13 December 2026)

### Record and replay
- **[stabletoolbench]** Guo et al., *StableToolBench: Towards Stable Large-Scale Benchmarking on
  Tool Learning of Large Language Models*, arXiv 2403.07714, 2024 (Findings of ACL 2024
  **(verify venue)**). https://arxiv.org/abs/2403.07714
  ToolBench results could not be reproduced months later because real APIs changed. Fix: a
  cache keyed by (category, tool, API, arguments); on a miss the real API, then a GPT-4
  simulator that invents a reply.
  *Used:* evidence that record and replay is needed; we reject invented replies (fake telemetry).
- **[agentcheck]** *AgentCheck: A Reproduce-Intervene-Mitigate Workbench for LLM Agents over
  MCP*, arXiv 2607.11098, 2026 **(verify authors)**. https://arxiv.org/abs/2607.11098
  Records tool responses keyed by (tool, arguments, call index); rerunning 36 scenarios on the
  cache gives identical outcomes.
  *Used:* check replay fidelity instead of assuming it.
- **[vcrpy]** *VCR.py* (Python library). https://vcrpy.readthedocs.io/
  Records HTTP requests once and replays them; record modes once, new_episodes, none, all;
  default match on method, scheme, host, port, path, query; an unrecorded request is an error.
  *Used:* chosen for DAQ-1 replay (match on method, path, query); tested on 2026-12-13.
- **[pytest-recording]** Kiwi.com, *pytest-recording* (pytest plugin for VCR.py).
  https://github.com/kiwicom/pytest-recording
- **[mcptape]** *mcptape*, record and replay of MCP sessions.
  https://github.com/vallme2003/mcptape
  Proxy at the MCP message level; an unrecorded request is a JSON-RPC error; secrets removed at
  record time. *Used:* remove private details at record time; we record one layer lower (HTTP)
  so the tool code runs in tests.
- **[agentreplay]** *agentreplay*. https://github.com/NAMAN-VERMA-02/agentreplay
- **[reprise]** *reprise*. https://github.com/itsshreyasbhardwaj-design/reprise

### Controlled environments and grading from state
- **[webarena]** Zhou et al., *WebArena: A Realistic Web Environment for Building Autonomous
  Agents*, ICLR 2024. https://arxiv.org/abs/2307.13854
  Self-hosted, reproducible environment. *Used:* record from our own partition, not production.
- **[taubench]** Yao et al., *τ-bench: A Benchmark for Tool-Agent-User Interaction in Real-World
  Domains*, arXiv 2406.12045, 2024 **(verify)**. Grades from the final state of the environment.
  *Used:* answer keys computed from the recording.
- **[appworld]** Trivedi et al., *AppWorld*, ACL 2024 **(verify)**. Simulated apps with 457 APIs;
  a deterministic backend that was costly to build.
- **[bench-repro-2605.11030]** arXiv 2605.11030 (2026), comparison of agent benchmarks by
  reproducibility **(verify title and authors)**. https://arxiv.org/pdf/2605.11030
