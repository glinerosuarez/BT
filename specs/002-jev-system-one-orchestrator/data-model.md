# Data Model: TypeSafe AI Jev System One Orchestrator

## 1. Jev Invocation Payload Models

### Input `state` Schema
The candidate job dictionary is transformed into a clean, typed state payload passed to `client.system_one`:

```python
class JevJobState(TypedDict):
    id: int
    title: str
    company: str
    location: str
    description: str
    is_internship: bool
    stage2_combined_label: str  # "pass" | "review"
    profile_match_score: float | None
    source: str | None
```

---

## 2. Jev Question Definitions

### A. Eligibility Gates (`Noul`)
Each hard gate is framed as a `Noul` question returning a probability `noul` in `[0.0, 1.0]`.

| Question Name | Type | Target True Condition (Probability >= 0.50) |
|---|---|---|
| `is_sponsorship_eligible` | `Noul` | Candidate requiring future H-1B visa sponsorship is eligible. Returns False if role states "no sponsorship", "citizens only", security clearance, or export controls. Returns True for standard intake survey forms. |
| `is_degree_eligible` | `Noul` | Candidate is a Master's student. Returns False only if posting is exclusively restricted to undergraduate / Bachelor's students. Returns True if degree is unspecified or accepts graduate students. |
| `is_term_and_workload_eligible` | `Noul` | For internships: Summer roles or part-time (<=20h/wk) Remote/LA are eligible. Defaults to Summer/True if term is unspecified. For full-time: Always True (year-round). |
| `is_compensation_eligible` | `Noul` | Role is paid. Returns False if explicitly unpaid, volunteer, academic credit only. Defaults to Paid/True if compensation is omitted. |
| `is_seniority_eligible` | `Noul` | Candidate seeks entry-level / early-career (0–2 yrs). For SWE/ML, returns False if requiring senior/staff/5+ years. For Data Engineering, returns True for any level. |

### B. Profile Routing (`Choice`)

```python
target_profile_question = Choice(
    instructions="Select the single best candidate profile that matches the primary technical responsibilities of this role.",
    criteria={
        profile_name: None for profile_name in available_profile_names
    }
)
```

### C. Fit Evaluation (`Score` - Optional Diagnostic)

```python
fit_score_question = Score(
    instructions="Rate the overall candidate match against the job requirements on a scale from 1 (poor) to 5 (exceptional).",
    criteria=[
        "1: Conflicting requirements or major prerequisites missing",
        "2: Weak alignment with significant skill gaps",
        "3: Adequate baseline match across core competencies",
        "4: Strong alignment with primary technical stack",
        "5: Perfect fit with core skills, domain, and experience level",
    ]
)
```

---

## 3. Decision Composite Logic & Schema Mapping

The compound answers from Jev are mapped directly into the existing `ApplyDecision` schema without altering downstream contracts:

```python
class ApplyDecision(BaseModel):
    action: Literal["apply", "skip"]
    profile_name: str | None = None
    rationale: str = Field(min_length=1, max_length=2500)
    alternatives: list[str] = Field(default_factory=list, max_length=3)
    label_considered: Literal["pass", "review"]
```

### Composite Mapping Algorithm:

```mermaid
flowchart TD
    Start["Receive Jev SystemOneResponse"] --> CheckGates{"All 5 Nouls >= 0.50?"}
    CheckGates -- "No (Any Noul < 0.50)" --> GateFail["action = 'skip'<br/>profile_name = None<br/>rationale = List failed gates with probabilities"]
    CheckGates -- "Yes (All Nouls >= 0.50)" --> GatePass["action = 'apply'<br/>profile_name = choices['target_profile'].choice<br/>rationale = Profile fit details + gate breakdown"]
    GateFail --> Output["Return ApplyDecision"]
    GatePass --> Output
```

---

## 4. State Transitions (`workflow_items`)

The existing state machine in `job_hunter.db` is 100% preserved:

```mermaid
stateDiagram-v2
    [*] --> queued: Job discovered & seeded
    queued --> evaluating: Selected in daily intake batch
    evaluating --> planned: Jev all gates pass -> action='apply'
    evaluating --> skipped: Jev any gate fails -> action='skip'
    evaluating --> queued: API transient failure -> retry with backoff
    planned --> [*]: Dispatched to application pipeline
    skipped --> [*]: Terminal state
```
