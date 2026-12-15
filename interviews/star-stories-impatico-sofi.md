# STAR Interview Stories: Impatico & SoFi

Built through Socratic drill sessions. Every metric, tradeoff, and retrospective point below is verified and ready for live behavioral interviews.

---

## Part 1: Impatico — v1 to v2 Investor Pivot & Prompt Architecture

### Story Summary (Core Facts)
- **Company / Role**: Impatico (Founding Engineer / AI Engineer Intern, early-stage startup in Los Angeles)
- **Baseline**: v1 document extraction pipeline over 1,000+ corporate ESG reports reached 80% precision (up from 50% zero-shot via Phoenix/OpenTelemetry evals, OCR, VLMs, and RAG).
- **Technical Diagnosis**: An SME reviewing v1 outputs spotted an attention-dilution pattern: when a single prompt asked for multiple fields together, the model did well on one field and degraded on the others.
- **Business Trigger**: The CEO met potential investors at a conference in New York City and wanted to demo the platform with companies from those investors' own industries.
- **Stakeholder Tension**:
  - **SMEs** wanted maximum accuracy and pushed back on leaving any fields bundled.
  - **CTO / CEO** wanted to ingest as many domain-relevant companies as possible before the investor presentation.
- **Decision (Hybrid Split)**: Instead of building full v2 (one prompt per field) or pausing accuracy work to ingest raw v1 data, I proposed and shipped a hybrid 3-prompt split: singling out only the two highest-impact ESG fields (`commitment statement` and `pillars`) while leaving the remaining fields bundled.
- **Why Those Two Fields**: ESG reports follow a hierarchy (`commitment statement` -> `pillars` -> `goals`). Getting the top two layers right anchors everything downstream, and because ESG reports are published annually, 2 extra LLM calls per report was a negligible one-time batch cost.
- **Operational Benefit**: Shipping the hybrid split quickly let SMEs audit and validate v2 outputs while engineering simultaneously ingested new companies.
- **Measured Results**:
  - Accuracy on the two singled-out fields jumped close to 100% on the existing eval set (exposing eval-set saturation and the need for a larger, harder eval dataset).
  - Ingested ~20 additional organizations in the investors' target industries in time for the demo.
- **Known Tradeoff / Next Step**: `goals` remained in the bundled prompt even though `goals` depends on `pillars`, keeping `goals` accuracy below average and creating a pillar-goal misalignment risk. The planned next step was chaining `pillars` output as an explicit upstream input to a dedicated `goals` pipeline.

---

### Q1. Tell me about a time you had to navigate conflicting stakeholder priorities and adapt your technical plan mid-project.

**Situation.** At Impatico, our v1 ESG document extraction pipeline had reached 80% precision, and an SME reviewing the outputs spotted that when one prompt extracted multiple fields together, the model did well on one field and dropped quality on the others. I started building v2 to split extraction into one prompt per field. Midway through, our CEO met potential investors at a conference in New York City and needed to demo the platform with companies from those investors' industries.

**Task.** We had two competing requests: the SMEs pushed for full accuracy before adding more data, while the CTO and CEO wanted to ingest as many target-industry companies as possible for the demo. I needed a plan that improved accuracy where it mattered most without delaying data ingestion.

**Action.** I proposed a hybrid 3-prompt split instead of full v2 or pausing accuracy work. Because ESG reports follow a clear hierarchy where everything stems from a company's `commitment statement` and its `pillars`, I singled out those two highest-value fields into their own prompts and left the rest bundled. Paying two extra LLM calls per report was cheap because ESG reports are published annually, so ingestion is a one-time yearly batch job. Shipping that intermediate split quickly also let us pipeline the team's work: while SMEs audited the new v2 outputs, engineering ingested new companies in parallel.

**Result.** Accuracy on the singled-out fields jumped close to 100% on our evaluation records, and we added roughly 20 new organizations in the investors' target industries in time for the demo.

---

### Q2. Follow-ups & Adversarial Pushback

**Q2a: "Doesn't near-100% on your existing eval set mean you might have overfit?"**
> Yes, overfitting was a real risk. Seeing accuracy hit near 100% on the existing eval records actually told us our eval set had saturated and needed more diverse, harder examples before we could trust further prompt tuning. I did not get to build that expanded eval set before the demo, so I flagged it as a gap rather than treating near-100% as proof of perfection.

**Q2b: "What broke or risked breaking by leaving the other fields bundled?"**
> `goals` stayed in the bundled prompt even though each goal belongs to a specific `pillar` on the platform. Because `goals` did not take the extracted `pillars` as an upstream input, its accuracy stayed below average and risked pillar-goal misalignment. Chaining the `pillars` pipeline as an explicit dependency into a dedicated `goals` pipeline was the clear next step.

**Q2c: "What would you keep the same and what would you do differently?"**
> I would keep the tight feedback loop with SMEs, since their output review is what uncovered the multi-field attention problem in the first place. What I would do differently is map out field dependencies (like `commitment statement` -> `pillars` -> `goals`) with the SMEs before writing any v2 code, instead of discovering the `pillars` -> `goals` dependency mid-implementation.

---

## Part 2: SoFi — Daily Transaction Reporting Modernization

*(Pending Socratic drill session)*

---

## Part 3: Cal Hacks 13.0 — Spindle (User-Side Email Privacy Gateway for AI Agents)

### Project Summary (Core Facts)
- **Event / Repo**: Cal Hacks 13.0 (Solo build) — `github.com/glinerosuarez/spindle`
- **Problem**: Giving AI coding or desktop agents (Claude Code, Cursor, Windsurf) access to an inbox exposes OTPs, bank accounts, medical records, and hidden prompt injections. Enterprise DLP protects companies deploying models, not end users connecting third-party agents.
- **Stack**: Python 3.12, `uv`, MCP SDK 2.x (`stdio`), FastAPI + HTMX, SQLite (WAL), BeautifulSoup, Meta Muse / Llama 3.2 (classification), Claude (Policy Assistant), `pytest` (68 passing tests).
- **Architecture (4 Protection Layers & 16-Stage Redaction)**:
  1. **Deterministic Category Denials**: Health and auth emails are withheld at the gateway before content is evaluated.
  2. **Hidden-Text Injection Detector**: BeautifulSoup catches text concealed via `display:none`, `visibility:hidden`, `opacity:0`, `font-size:0/1px`, white-on-white text, or `hidden` attributes.
  3. **Injection Heuristics & LLM Guard**: 6 regex heuristics (`ignore_instructions`, `addresses_ai`, `summary_hijack`, `secret_request`, `exfil_link`, `concealment`) + small language model validation.
  4. **16-Stage Redaction Engine**: Masks OTPs, password reset links, credit cards (with Luhn validation), bank/routing numbers, SSNs, medical record IDs, and addresses across `light`, `standard`, and `strict` modes.
- **Control Plane & Governance**: Local FastAPI + HTMX dashboard (`127.0.0.1:8765`) with live audit logs, a human-in-the-loop approval queue (handling Cursor CLI's ~60s MCP tool timeout via `SPINDLE_APPROVAL_TIMEOUT=50`), governed `send_email` outbox checks, and a Claude Policy Assistant that computes structured diffs and requires explicit confirmation before loosening any privacy rule.

### Q1. Tell me about a standalone AI security or agent infrastructure project you built end-to-end.

**Situation.** Connecting AI agents like Claude Code or Cursor to personal email gives them unrestricted access to OTPs, bank statements, medical records, and indirect prompt injections hidden in HTML emails. Existing enterprise DLP tools protect organizations deploying models, leaving individual users unprotected.

**Task.** Build a local-first privacy gateway solo during Cal Hacks 13.0 that sits between an inbox and any MCP-compatible agent, enforces per-agent policies deterministically, blocks prompt injections, and supports real-time human approval without breaking agent workflows.

**Action.** I built Spindle in Python 3.12 as a localhost MCP server over `stdio` exposing five governed tools (`search_email`, `read_email`, `send_email`, `check_approval`, `my_permissions`). Rather than relying solely on an LLM judge, I layered four defenses: deterministic category denials for health and auth mail, a BeautifulSoup hidden-text extractor for concealed HTML injections, six regex heuristics paired with a small classifier (Meta Muse / Llama 3.2), and a 16-stage redaction engine (including Luhn-validated card masking). I backed it with SQLite WAL for audit logging and a FastAPI + HTMX dashboard where users inspect redaction diffs, approve gated reads in real time, and update YAML policies in plain English through a Claude Policy Assistant that flags privacy-loosening edits.

**Result.** Shipped a complete, agent-agnostic MCP gateway with 68 passing tests, demonstrated live before/after protection in Cursor CLI and Claude Code, and preserved zero-latency demo resets via cached classifications.

### Q2. Follow-ups & Adversarial Pushback

**Q2a: "Why not just use a Frontier LLM to filter emails instead of 16 regex/deterministic stages?"**
> An LLM filter can be tricked by the exact same indirect prompt injections it is trying to block, and paying frontier-model latency on every email read breaks interactive agent loops. Deterministic category denials, HTML visibility checks, and Luhn-validated redaction give hard guarantees that cannot be jailbroken, while the small model handles semantic classification.

**Q2b: "What broke or surprised you when wiring MCP human-in-the-loop approvals to real clients?"**
> Cursor CLI enforces a hard ~60-second timeout on MCP tool calls, which would fail mid-approval if a user took longer to click Approve in the dashboard. I set `SPINDLE_APPROVAL_TIMEOUT=50` and added `check_approval` so agents can poll cleanly without hanging or timing out the connection.

---

## Part 4: SHPE Rockwell Automation Hackathon — Enterprise Voice Operations Architecture

### Project Summary (Core Facts)
- **Event / Outcome**: SHPE National Convention Rockwell Automation Hackathon — **National Finalist (Top 27 Nationwide)**, invited to Indianapolis.
- **Problem**: Industrial and enterprise technical support teams handle live voice calls containing sensitive customer/plant PII while needing fast, accurate troubleshooting grounded in dense technical manuals, where hallucinated instructions create safety and compliance risks.
- **Architecture**: End-to-end enterprise voice operations design combining:
  1. **Streaming Speech-to-Text (STT)** with **real-time PII redaction** before transcripts hit downstream LLM or retrieval layers.
  2. **Knowledge Retrieval Layer (RAG)** over technical support documentation with **zero-trust citations** so every suggested step maps to a verifiable source span.
  3. **Human-in-the-Loop (HITL) Confirmation** before executing or relaying high-impact operational actions.

### Q1. Describe a system you designed for a high-stakes or regulated support environment.

**Situation.** In industrial technical support, live voice interactions often include sensitive customer or facility data, and an unverified AI troubleshooting step can cause downtime or safety issues.

**Task.** For the SHPE National Convention Rockwell Automation Hackathon, design an enterprise voice operations architecture that assists support engineers in real time without leaking PII or surfacing ungrounded model advice.

**Action.** I designed a four-stage architecture: streaming speech-to-text paired with real-time PII redaction at the ingestion boundary so sensitive data never reaches downstream models; a knowledge retrieval layer indexing technical manuals; zero-trust citation enforcement requiring every surfaced recommendation to link to verified source passages; and human-in-the-loop confirmation gates for operational actions.

**Result.** Selected as a Top 27 National Finalist nationwide for the SHPE National Convention in Indianapolis.

---

## Part 5: Rabbit Hole Outside Work & School

*(Pending Socratic drill session)*
