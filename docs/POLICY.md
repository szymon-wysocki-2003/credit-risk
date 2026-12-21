# Retail Credit Policy & Decision Model — v1.0

**Scope:** unsecured retail lending — cash loan, consolidation loan, overdraft, credit card, 0% instalment loan, BNPL.
**Status:** Layers 0–2 adopted from the working specification (`docs/policy_L0_L2_source.pdf`); Layers 3–4 defined in this document.
**Engine:** `backend/policy.py` (rules) + `backend/policy_config.py` (all parameters). Every number in this document has exactly one source in `policy_config.py`.
**Design principles**

1. **Autonomous first.** The engine decides by itself wherever the rules give a clear answer. An analyst only sees cases that carry a named trigger code.
2. **Binary by default.** Each rule returns PASS or FAIL. Ambiguity is handled by explicit trigger codes and a closed catalogue of exceptions, not by judgement inside the engine.
3. **Separation of duties.** The ML model estimates risk (PD). The policy decides. The analyst may deviate only through a catalogued exception and within their delegated authority.
4. **Explainable and auditable.** Every decision stores: policy version, every rule evaluated, trigger codes, the offer calculation and the client-facing reason codes.

---

## Decision outcomes

| Outcome | Meaning | Case status |
|---|---|---|
| `APPROVE` | Straight-through processing (STP): approved for the requested amount, no human touch | `DECIDED` (decided by `ENGINE`) |
| `COUNTER_OFFER` | Request not affordable / above the grade cap, but a lower amount or longer term is; the client accepts or declines in the portal | `OFFER_PENDING` |
| `MANUAL_REVIEW` | At least one trigger code (Layer 4) — goes to the public analyst queue | `NEW` |
| `REJECT` | Hard stop, fraud, risk grade F, affordability or cooling-off failure | `AUTO_REJECTED` |
| `HOLD` | Data quality issue the applicant can fix (missing consent, stale income window…) | `AWAITING_DOCUMENTS` + chat message |
| `AUTO_CLOSE` | Technical bureau error on a small amount (DQ_005) | `AUTO_CLOSED` |

Evaluation order: **Layer 0 → 1 → 2 → 3 → 4.** The first REJECT / HOLD / AUTO_CLOSE stops evaluation. Trigger codes are collected across all layers.

The engine runs twice:
- **Pre-screen** at application submission (Layers 0–2 and the risk grade). Knock-outs are rejected immediately, so the client never uploads documents for a case that cannot succeed.
- **Full evaluation** after the documents are submitted (all layers, offer calculation, routing).

---

## Layer 0 — Data Quality Gate

Critical fields: PESEL, first and last name, sex, date of birth (both derived and validated against PESEL), ID card number (checksum), e-mail, phone, product, amount, term.
Required consents: GDPR, AML, KYC, BIK, BIG, KRD, CRIF, truthfulness statement.

| Code | Event | Action | Owner |
|---|---|---|---|
| DQ_001 | Missing critical field or consent | HOLD — return for completion | Advisor / client |
| DQ_002 | Name / birth date inconsistent with PESEL | HOLD — correct and re-validate | Advisor / client |
| DQ_003 | Applicant geolocated outside Poland | MANUAL REVIEW (verification team), no auto-reject | Verification |
| DQ_004 | Income window not current (see below) | HOLD — request current bank statements | Advisor / client |
| DQ_005 | External database error, amount ≤ **10,000 PLN** | AUTO_CLOSE, 1-day cooling-off, new application needed. Client message: "A technical error occurred and we are already working on it." | Engine |
| DQ_005b | External database error, amount > 10,000 PLN | MANUAL REVIEW — analyst queries the database manually | Analyst |
| DQ_006 | PSD2 / AIS download failed | Statement upload path unlocked (informational) | Advisor / client |
| DQ_007 | PESEL reservation active | Informational: must be lifted before signing | Client |

**Data validity (TTL):** BIK report pulled after a rejection is valid 30 days; after a consent, 7 days. Identity verification, PSD2/AIS and bank statements are required for every application.

**Income window — 6 full months, cutoff on day 9:** application day ≤ 9 → months M-7 … M-2; day ≥ 10 → months M-6 … M-1 (e.g. 9 Dec → May–Oct; 10 Dec → Jun–Nov).

## Layer 1 — Hard stops (no exception possible)

| Code | Rule | Action |
|---|---|---|
| HS_001 | Age < 18 at application, or > 75 at final instalment | REJECT |
| HS_002 | No PESEL / no PL residency / no valid residence document | REJECT |
| HS_003 | Current arrears: > 50 PLN older than 2 days in the last 7 days, or > 100 PLN in the last 30 days | REJECT |
| HS_004 | Repeated arrears > 100 PLN/month in the last 3 years (chronic / irregular repayment) | REJECT |
| HS_005 | Debt collection in the last 12 months; debt sale or litigation with a creditor in the last 36 months | REJECT |
| HS_006 | Consumer bankruptcy in the last 5 years | REJECT |
| HS_007 | BIG / KRD negative entry > 200 PLN, or any amount registered in the last 30 days | REJECT |
| HS_008 | Sanctions / AML exclusion list hit | REJECT |
| RF_001 | Politically exposed person (PEP) | MANUAL REVIEW |
| HS_009 | Income source not eligible or not paid as required (table below) | REJECT |
| HS_010 | Employment tenure below the minimum (table below) | REJECT |

**Eligible income** (net monthly; only the amount verified over the 6-month window counts):

| Source | Payment channel | Min. tenure |
|---|---|---|
| Employment contract (UoP) | bank account, or cash with ZUS + employer certificate | 6 months (3–5 months → TR_001) |
| Mandate contract, company, rental, alimony, 800+, foreign income | bank account only | 6 months (3–5 months → TR_001) |
| Sole trader / B2B (JDG) | bank account only | 12 months |
| Pension / disability pension | bank account only | none |

**Cooling-off periods** — a new application inside the period is rejected (`CP_xxx`):

| Previous outcome | Period | Code |
|---|---|---|
| Technical database error (small amount) | 1 day | CP_001 |
| Hard stop (Layer 1) | 30 days | CP_002 |
| Analyst rejection | 45 days | CP_003 |
| Approval (credit granted) | 30 days | CP_004 |
| Client permanently blacklisted | forever | CP_005 |

## Layer 2 — Anti-fraud & velocity

| Code | Rule | Action |
|---|---|---|
| FR_001 | Tampered bank statement or identity document | REJECT (fraud) |
| FR_002 | Material mismatch between documents, AIS transfers and the declaration (declared income > verified income by more than **20 %**) | REJECT (fraud) |
| FR_003 | Connection through VPN / proxy | REJECT (fraud) |
| FR_004 | Same phone / e-mail used by other PESEL numbers | Accepted (informational) |
| VEL_001 | 3 or more applications in the last 30 days, or a new application after 1 approved one | MANUAL REVIEW |

Fraud rejections disclose no details to the client (see reason code `RJ_GEN`).

---

## Layer 3 — Risk grade & affordability

### 3.1 Risk grade

The grade is the **worse** of two independent views:

| Grade | ML model PD | BIK score (1–100) | Decision path |
|---|---|---|---|
| A | < 2.5 % | ≥ 80 | STP |
| B | 2.5 – 4.0 % | 70 – 79 | STP |
| C | 4.0 – 5.5 % | 60 – 69 | STP up to 20,000 PLN, above → TR_003 |
| D | 5.5 – 7.0 % | 50 – 59 | MANUAL REVIEW (TR_003) |
| E | 7.0 – 10.0 % | 40 – 49 | REJECT (RS_001); amount ≤ 10,000 PLN and affordable → MANUAL REVIEW with exception EX_02 (senior analyst) |
| F | ≥ 10.0 % | < 40 | REJECT (RS_002) — no exception |

No BIK history (thin file): BIK view = grade **C**; amounts above 5,000 PLN → TR_004.

### 3.2 Exposure caps (how much the client can borrow)

Total unsecured exposure after the new deal = existing unsecured balances + full limits of existing revolving products + the new amount (limit). It must not exceed **any** of:

| Grade | Absolute cap (PLN) | Income multiple (× verified net monthly income) |
|---|---|---|
| A | 200,000 | 15 × |
| B | 150,000 | 12 × |
| C | 80,000 | 9 × |
| D | 40,000 | 6 × |
| E (exception only) | 10,000 | 3 × |

Bank-wide maximum per client: **200,000 PLN**. For consolidation, balances being repaid by the new loan are excluded from existing exposure.

### 3.3 Affordability (DSTI)

DSTI = (existing instalments + new instalment) / verified net monthly income.

| Verified net income | Max DSTI |
|---|---|
| < 3,000 PLN | 40 % |
| 3,000 – 6,000 PLN | 50 % |
| > 6,000 PLN | 60 % |

Instalment rules: amortising loans use the annuity at product APR; revolving limits (existing and new) count as **3 % of the limit** per month; existing instalments being consolidated are excluded.

**Cost of living** (on top of DSTI, prevents over-indebtedness of low earners):
living cost = 1,300 PLN for the applicant + 900 PLN per additional adult + 700 PLN per dependent child, or the declared household cost if higher.
Disposable income after all instalments and living cost must stay **≥ 300 PLN** (buffer).

`RS_003` — affordability failure: if no offer fits (see 3.5) → REJECT.

### 3.4 Product parameters

| Product | Amount / limit (PLN) | Term (months) | APR for instalment calc. | Notes |
|---|---|---|---|---|
| CASH_LOAN | 1,000 – 150,000 | 6 – 120 | 14.9 % | |
| CONSOLIDATION | 5,000 – 200,000 | 12 – 120 | 12.9 % | ≥ 1 existing debt to repay |
| OVERDRAFT | 500 – 30,000 | 12 (renewable) | 3 % of limit | income paid to account |
| CREDIT_CARD | 500 – 50,000 | revolving | 3 % of limit | |
| INSTALMENT_0 | 300 – 30,000 | 3 – 36 | 0 % | |
| BNPL | 50 – 3,000 | 1 – 3 | 0 % | grade A–C only, no exceptions |

### 3.5 Offer calculation (automatic)

1. Max amount = min(product max, grade absolute cap − existing exposure, income multiple cap − existing exposure, amount affordable at the max term under DSTI and cost-of-living rules).
2. Requested amount ≤ max amount at the requested term → **APPROVE** (or MANUAL REVIEW if a trigger is present).
3. Otherwise the engine tries the **same amount with a longer term** (up to the product maximum), then the **maximum amount** at the maximum term. If that is ≥ the product minimum → **COUNTER_OFFER**; otherwise **REJECT RS_003**.
4. Counter-offers below **50 %** of the requested amount are still made; the client decides.
5. The client may **accept** (the offer is re-evaluated; Layer 4 triggers such as TR_002 still apply), **decline** (case closed, no cooling-off), or — only when the original request is within the exception bands EX_03 / EX_04 / EX_05 — **ask for individual review** (MANUAL REVIEW with those exceptions and the matching authority level).

### 3.6 STP thresholds

| Rule | Code |
|---|---|
| Requested amount > **50,000 PLN** — always manual, even for grade A | TR_002 |
| Grade C and amount > 20,000 PLN | TR_003 |
| Small / large amount boundary for DQ_005 | 10,000 PLN |

---

## Layer 4 — Routing, exceptions & governance

### 4.1 Trigger codes (MANUAL REVIEW)

| Code | Trigger | What the analyst checks |
|---|---|---|
| RF_001 | PEP | Source of funds, senior sign-off |
| DQ_003 | Foreign geolocation | Identity, purpose |
| DQ_005b | Bureau error, larger amount | Manual bureau query |
| VEL_001 | Application velocity | Purpose, possible fraud ring |
| TR_001 | Tenure 3–5 months (6 required) | Additional documents (contract, ZUS) → exception EX_01 |
| TR_002 | Amount above STP threshold | Full underwriting |
| TR_003 | Grade D, or grade C above 20,000 PLN | Full underwriting |
| TR_004 | Thin BIK file and amount > 5,000 PLN | Income stability, bank statements |
| TR_005 | DSTI within +5 pp above the limit | Exception EX_03 |
| TR_006 | Cash-paid UoP income | ZUS + employer certificate |
| TR_007 | Final instalment at age 70–75 | Pension income continuity |
| TR_008 | Client whitelisted (BYPASS) and the policy would reject | Analyst decides, exception logged |
| TR_009 | Exposure within +20 % above the grade cap | Exception EX_04 |

### 4.2 Exception catalogue

Only the exceptions below may be granted. Anything else, and **any** Layer 1 hard stop or Layer 2 fraud rule, is **not** exceptionable.

| Code | Exception | Max. deviation | Minimum authority |
|---|---|---|---|
| EX_01 | Shorter tenure with additional documents | 3 months instead of 6 (not for JDG) | Analyst |
| EX_02 | Risk grade E | amount ≤ 10,000 PLN, DSTI ≤ limit | Senior analyst |
| EX_03 | DSTI above the limit | + 5 pp | Senior analyst |
| EX_04 | Exposure above the grade cap | + 20 % | Credit manager |
| EX_05 | Cost-of-living buffer | buffer down to 0 PLN | Senior analyst |
| EX_06 | More than 2 exceptions on one case | — | Credit committee |

**Not exceptionable:** HS_001–HS_010, FR_001–FR_003, CP_005 (blacklist), sanctions, grade F, BNPL rules, bank-wide 200,000 PLN cap.

### 4.3 Delegation of authority (DoA)

The required level is the highest of: the amount level and every exception level.

| Level | Role (demo user) | Max total exposure after the deal | Exceptions |
|---|---|---|---|
| 1 | Analyst (`analyst_1`) | 50,000 PLN | EX_01 |
| 2 | Senior analyst (`senior_1`) | 100,000 PLN | EX_01–03, EX_05 |
| 3 | Credit manager (`manager_1`) | 200,000 PLN | EX_01–05 |
| 4 | Credit committee / CRO (`committee_1`) | above 200,000 PLN (not offered in v1) | all incl. EX_06 |

An analyst below the required level cannot approve: the case must be escalated. Approval also requires every required document to be `VERIFIED` (four-eyes on documents). Rejections may be issued at any level.

### 4.4 Reason codes & client messages

Client messages comply with the Consumer Credit Act (art. 9 — information about a database check that caused the refusal) and GDPR art. 22 (automated decision: right to human intervention, to express a view and to contest).

| Reason code | Internal codes | Message to the client |
|---|---|---|
| RJ_BIK | HS_003, HS_004, HS_005, HS_006 | "We cannot grant the credit based on information from the Credit Information Bureau (BIK). You can obtain your BIK report free of charge." |
| RJ_BIG | HS_007 | "We cannot grant the credit based on information from an economic information bureau (BIG/KRD). You may request the data from the bureau." |
| RJ_AFF | RS_003 | "Your current income and obligations do not allow us to grant the requested credit safely." |
| RJ_RISK | RS_001, RS_002 | "Your application does not meet our credit risk criteria." |
| RJ_ELIG | HS_001, HS_002, HS_009, HS_010 | "Your application does not meet the eligibility criteria (age, residency, income source or employment period)." |
| RJ_COOL | CP_001 – CP_004 | "A new application can be submitted after {date}." |
| RJ_GEN | HS_008, FR_001 – FR_003, CP_005, analyst rejection | "We are unable to grant the credit." |
| RJ_TECH | DQ_005 | "A technical error occurred and we are already working on it. Please submit a new application tomorrow." |

Every automated refusal also carries: *"This decision was made automatically. You have the right to obtain human intervention, to express your point of view and to contest the decision — reply in the application chat."*

---

## Change control

Policy parameters change only via `policy_config.py` with a new `POLICY_VERSION`. The version is stored with every decision, so each decision can be replayed against the rules in force at the time.

---

## Sandbox (demo environment only)

The demo has no real bureau or AIS connection. `backend/simulation.py` provides:
- a deterministic, mostly clean bureau report per PESEL (BIK score, loans, limits);
- **22 named scenarios** (e.g. `CLEAN_PRIME`, `AFFORDABILITY_TIGHT`, `PEP`, `VPN`, `BIK_ARREARS`, `BUREAU_ERROR_SMALL`) that force a specific policy path;
- model inputs drawn from a pool of **real out-of-time feature vectors** (`ml/artifacts/sample_feature_pool.json`, built by `ml/04_build_sample_pool.py`), so the ML PD is genuine model output.

`POST /admin/sample-data` (button *Generate sample data* in the analyst panel) creates synthetic applications through the real engine; all are flagged **SAMPLE**.
