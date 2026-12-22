# Retail Credit Policy & Decision Model — retail-2.5

**Scope:** unsecured retail lending — cash loan, consolidation loan, overdraft, credit card, 0% instalment loan, BNPL.
**Version:** `retail-2.5` (**2.5:** intake validation before the engine — product range, contact data, residency and loan purpose are checked when the application is received and a wrong value is answered at once instead of by PR_001; an analyst adjustment that breaks an affordability limit **cannot be saved**; a reply to a request for additional documents needs at least one requested file **or** the client's written explanation; the client sees the list of requested documents; the consolidation debt list is shown only to the client whose PESEL and ID card match; model-only scoring (`/predict`) is a sandbox call that does not reach the queue unless asked. **2.4:** two roles only — the *risk analyst* analyses and issues a **recommendation for any amount**, the *risk approver* gives **every approval** (or rejects, or returns the case to the analyst), may also analyse and decide cases alone, and runs quality control; no escalation chain; the analyst may **cut the amount or shorten the term** (re-evaluated by the engine, audited); client portal stage 1 starts with the **product choice** and an amount / term screen with the indicative offer (instalment, APRC, total to repay). **2.3:** minimum living cost for children: 1,100 PLN for the first dependent child and 300 PLN for each next one. **2.2:** analyst path with internal notes and four-eyes approval, basic rejection reason for analyst refusals, quality control of automatic decisions with a configurable sampling rate, portfolio dashboard. 2.0: **Sigma / Alpha / Beta** segments, PD derived from the BIK score, internal scorecard, LTI / DTI limits. **2.1:** affordability is never exceeded — exceptions are documentary only; card / overdraft / BNPL burden 5 % of the limit; behavioural analysis of the account (gambling, crypto, trading, payday loans, frequent credit); employer / own-business register check by NIP; shorter tenure or income history is always rejected; model risk management per KNF Recommendation W; client journey in 5 stages).
**Sources:** Layers 0–2 adopted from the working specification (`docs/policy_L0_L2_source.pdf`); Layers 3–4 defined in this document.
**Engine:** `backend/policy.py` (rules) + `backend/policy_config.py` (every parameter). Every number below has exactly one source in `policy_config.py`.

**Design principles**

1. **Autonomous first.** The engine decides by itself wherever the rules give a clear answer. An analyst sees only cases that carry a named trigger code.
2. **Binary by default.** Every rule returns PASS or FAIL. Grey areas are closed by explicit trigger codes and a closed catalogue of exceptions — never by judgement inside the engine.
3. **Separation of duties.** Bureau score and ML model estimate risk (PD); the policy decides; the analyst may deviate only through a catalogued exception within delegated authority.
4. **Explainable and auditable.** Each decision stores: policy version, every rule evaluated with its value and limit, PD and score breakdown, the amount calculation, trigger codes and client reason codes.
5. **Every situation has an answer.** Appendix A lists every possible situation and the engine's response; nothing is left undefined.

---

## Decision outcomes

| Outcome | Meaning | Case status |
|---|---|---|
| `APPROVE` | Straight-through processing (STP): approved for the requested amount, no human touch | `DECIDED` (decided by `ENGINE`) |
| `COUNTER_OFFER` | Request does not fit a limit, but a longer term or lower amount does; the client **authorizes or rejects** it on the offer screen (stage 4). There is no "send my original amount to an analyst" option | `OFFER_PENDING` |
| `MANUAL_REVIEW` | At least one trigger code (Layer 4) — goes to the public analyst queue | `NEW` |
| `REJECT` | Hard stop, fraud, score / PD below the lowest segment, no affordable amount, cooling-off | `AUTO_REJECTED` |
| `HOLD` | Data quality issue the applicant can fix (missing consent, stale income window…) | `AWAITING_DOCUMENTS` + chat message |
| `AUTO_CLOSE` | Technical bureau error on a small amount (DQ_005) | `AUTO_CLOSED` |

Evaluation order: **Layer 0 → 1 → 2 → 3 → 4.** The first REJECT / HOLD / AUTO_CLOSE stops evaluation. Trigger codes are collected across all layers.

The engine runs twice:
- **Pre-screen** at submission (Layers 0–2 and scoring / segment). Knock-outs are rejected immediately, so the client never uploads documents for a case that cannot succeed.
- **Full evaluation** after documents (all layers on verified income, amount calculation, routing).

**Client journey — 5 stages** (client portal):

| Stage | Screen | Client action | Engine |
|---|---|---|---|
| 1 | Application data | identity, product, income, **employer name and NIP** (or own business), **housing (own / family / rented + rent), monthly household costs, monthly instalments of current loans, credit card and overdraft limits held (revolving products only)** — all mandatory | — |
| 2 | Consents | a separate screen listing every consent; **Authorize** or **Reject**. Reject = no application, nothing is queried | Pre-screen (Layers 0–2, scoring) after authorization |
| 3 | Income verification | documents / AIS | Full assessment (all layers, behaviour, register) |
| 4 | Offer | the amount, term and instalment; **Authorize** or **Reject** (counter-offer or approved offer) | Re-evaluation of an authorized counter-offer |
| 5 | Decision | approved — agreement; analyst review — status and chat; refusal — reason and rights | — |

---

## Intake validation (before Layer 0)

An application whose data is invalid in form is refused when it is received (HTTP 422, nothing stored, no decision, no cooling-off). The client corrects the value and sends it again.

| Check | Rule |
|---|---|
| Product range | Amount and term inside the product's range (3.5 table); term fixed at 12 months for overdraft and credit card |
| Contact data | E-mail in a valid format; phone 9–15 digits (optional `+`); first and last name letters, spaces, hyphens and apostrophes only |
| Lists | Residency `PL`, `EU`, `PERMIT` or `NONE` (NONE is accepted here and rejected by HS_002); loan purpose `CAR`, `RENOVATION`, `CONSOLIDATION` or `ANY`; product, income source, housing, marital status and channel from their lists |
| Numbers | Finite numbers only (no Infinity / NaN) |

PR_001 stays in the engine as a safeguard for applications evaluated without intake (re-evaluation after an adjustment, routing test).

## Layer 0 — Data Quality Gate

Critical fields: PESEL, first and last name, sex, date of birth (both derived and validated against PESEL), ID card number (checksum), e-mail, phone, product, amount, term.
Required consents: GDPR, AML, KYC, BIK, BIG, KRD, CRIF, truthfulness statement.

| Code | Event | Action | Owner |
|---|---|---|---|
| DQ_001 | Missing critical field or consent | HOLD — return for completion | Advisor / client |
| DQ_002 | Name / birth date inconsistent with PESEL | HOLD — correct and re-validate | Advisor / client |
| DQ_003 | Applicant geolocated outside Poland | MANUAL REVIEW (verification team), no auto-reject | Verification |
| DQ_004 | Income window not current (see below) | HOLD — request current bank statements | Advisor / client |
| DQ_005 | External database error (BIK, BIG, KRD or CRIF — the failed source is recorded), amount ≤ **10,000 PLN** (`SMALL_AMOUNT_MAX`) | AUTO_CLOSE, 1-day cooling-off, new application needed. Client message: "A technical error occurred and we are already working on it." | Engine |
| DQ_005b | External database error (any source), amount > 10,000 PLN | MANUAL REVIEW — analyst queries the database manually; no automatic counter-offer (the analyst can approve at most the affordable offer) | Analyst |
| DQ_006 | PSD2 / AIS: at the start of the application the client chooses PSD2 (6 months of account history downloaded, shown to the analyst in *Account history*; it confirms the income, so no income documents or statements are needed, unless the income is paid in cash) or statements. If the download fails (sandbox: 15 % of attempts) or the client chooses statements, bank statements become the required document; for income paid to the account they replace the income documents (no contract or payslips on top). Income not paid to the account keeps its own documents | Statement upload path unlocked (informational) | Advisor / client |
| DQ_007 | PESEL reservation active | Informational: must be lifted before signing | Client |
| FLT_001 | ML model score unavailable (service error / no model input) | PD from BIK only; MANUAL REVIEW | Analyst |
| FLT_002 | BIK score outside the valid scale 0–600 (corrupted report) | Score treated as missing (thin-file rules); MANUAL REVIEW, analyst re-pulls the report | Analyst |

**Data validity (TTL):** BIK report pulled after a rejection is valid 30 days; after a consent, 7 days. Identity verification, PSD2/AIS and bank statements are required for every application.

| DQ_001 (cont.) | Also: housing type, rent (rented home), declared household costs, declared loan instalments, declared card / overdraft limits | HOLD | Client |
| DQ_008 | Employer (UoP, mandate) or own business (JDG, company): name missing or NIP invalid (10 digits, checksum weights 6-5-7-2-3-4-5-6-7) | HOLD — client corrects the NIP | Client |

**Income window — 6 full months, cutoff on day 9:** application day ≤ 9 → months M-7 … M-2; day ≥ 10 → months M-6 … M-1 (e.g. 9 Dec → May–Oct; 10 Dec → Jun–Nov).

## Layer 1 — Hard stops (no exception possible)

| Code | Rule | Action |
|---|---|---|
| HS_001 | Age < 18 at application, or > 75 at final instalment | REJECT |

**Age at final instalment:** instalment loans — application date + term. Revolving products (overdraft, credit card, 12-month renewable) — end of the current 12-month period; every renewal re-applies HS_001 and TR_007, so a limit is not renewed past age 75.
| HS_002 | No PESEL / no PL residency / no valid residence document | REJECT |
| HS_003 | Current arrears: > 50 PLN older than 2 days in the last 7 days, or > 100 PLN in the last 30 days | REJECT |
| HS_004 | Repeated arrears > 100 PLN/month in the last 3 years (chronic / irregular repayment) | REJECT |
| HS_005 | Debt collection in the last 12 months; debt sale or litigation with a creditor in the last 36 months | REJECT |
| HS_006 | Consumer bankruptcy in the last 5 years | REJECT |
| HS_007 | BIG / KRD negative entry > 200 PLN, or any amount registered in the last 30 days | REJECT |
| HS_008 | Sanctions / AML exclusion list hit | REJECT |
| RF_001 | Politically exposed person (PEP) | MANUAL REVIEW |
| HS_009 | Income source not eligible or not paid as required (table below) | REJECT |
| HS_010 | Employment tenure below the minimum (table below) — **no shortened-tenure exception**; checked on the declaration at stage 1 (pre-screen) and again on verified data | REJECT |
| HS_011 | Employer / own business **suspended or closed** in the register (CEIDG, KRS, REGON, VAT white list), looked up by the NIP the client entered | REJECT |
| TR_017 | Employer / own business **not found** in any register, or register unavailable | MANUAL REVIEW + EX_02 |
| HS_014 | Recent serious delay on any credit, even if cured: **90+ days past due in the last 24 months**, or **30+ days in the last 12 months** | REJECT |
| TR_018 | Older serious past delay: 30+ days past due in the 5-year bureau history, not caught by HS_014 | MANUAL REVIEW |
| TR_019 | Past delay under 30 days (e.g. 7 days) in the 5-year bureau history | MANUAL REVIEW |
| HS_012 | Verified income history on the account (AIS / statements) **shorter than 6 months** (all sources except pension) | REJECT (full assessment) |
| HS_013 | Unsecured debt the client keeps **≥ 300,000 PLN** (bank maximum): bureau loans without mortgages, card / overdraft limits, loans already granted by this bank; on a consolidation only the debts it does not repay. Checked already at stage 1 (pre-screen) | REJECT |

**Employer verification.** At stage 1 the client enters the employer's name and NIP (UoP, mandate) or their own business's name and NIP (JDG, company). The engine checks the NIP checksum (DQ_008) and the register status; the analyst sees name, NIP, REGON, register, status and registration date in the case view. Pension, rental and foreign income: no employer check.

**Eligible income** (net monthly; only the amount verified over the 6-month window counts):

| Source | Payment channel | Min. tenure |
|---|---|---|
| Employment contract (UoP) | bank account, or cash with ZUS + employer certificate (TR_006 + EX_01) | 6 months |
| Mandate contract, company, rental, foreign income | bank account only | 6 months |
| **Alimony, 800+ child benefit** | **not an income source** — supplementary, not entered and not counted in affordability; as the only income → HS_009 | — |
| Sole trader / B2B (JDG) | bank account only | 12 months |
| Pension / disability pension | bank account only | none |

**Cooling-off periods** — a new application inside the period is rejected (`CP_xxx`):

| Previous outcome | Period | Code |
|---|---|---|
| Technical database error (small amount) | 1 day | CP_001 |
| Hard stop (Layer 1) | 30 days | CP_002 |
| Analyst rejection | 45 days | CP_003 |
| Approval (credit granted) | 30 days | CP_004 |
| Client on the blacklist | until the approver removes the entry (Client lists, with a reason) | CP_005 |

## Layer 2 — Anti-fraud & velocity

| Code | Rule | Action |
|---|---|---|
| FR_001 | Tampered bank statement or identity document | REJECT (fraud) |
| FR_002 | Material mismatch between documents, AIS transfers and the declaration (declared income > verified income by more than **20 %**) | REJECT (fraud) |
| FR_003 | Connection through VPN / proxy | REJECT (fraud) |
| FR_004 | Same phone / e-mail used by other PESEL numbers | Accepted (informational) |
| VEL_001 | 3 or more applications (any outcome) in the last 30 days | MANUAL REVIEW |

**Behavioural analysis of the account** (full assessment; AIS or bank statements, last 90 days):

| Code | Pattern | Threshold | Action |
|---|---|---|---|
| BH_001 | Payday loans (chwilówki) disbursed | **≥ 3** in 90 days — excessive short-term borrowing | REJECT (`RJ_RISK`) |
| TR_016 | Payday loans disbursed | 1–2 in 90 days | MANUAL REVIEW |
| TR_014 | Gambling | ≥ 5 transactions or ≥ 5 % of outflows to gambling operators | MANUAL REVIEW + EX_03 |
| TR_014 | Crypto | ≥ 20 % of outflows to crypto exchanges | MANUAL REVIEW + EX_03 |
| TR_014 | Frequent investments / trading | ≥ 10 transfers to brokers / FX / trading platforms | MANUAL REVIEW + EX_03 |
| TR_015 | Frequent new credit | ≥ 3 new loans or credit lines in 90 days | MANUAL REVIEW |

Behaviour is not known at the pre-screen (no AIS yet), so these rules run only at the full assessment.

A new application within 30 days of an **approval** never reaches VEL_001: it is rejected earlier by cooling-off **CP_004** (Layer 1).

Fraud rejections disclose no details to the client (see reason code `RJ_GEN`).

---

---

## Layer 3 — Scoring, segment & affordability

### 3.1 BIK score and PD_BIK

The policy uses the BIK score on a **400–560** scale (560 = best; values above 560 are capped at 560).

| Rule | Code | Result |
|---|---|---|
| BIK score outside 0–600 (data error) — checked **first** | FLT_002 | treated as no score + MANUAL REVIEW |
| BIK score < **400** | SC_001 → **RS_002** | REJECT (`RJ_BIK`) — PD above the 12.5 % ceiling |
| No BIK score (no credit history) | thin file | PD from ML only (3.3), segment capped at Alpha low, TR_004 above 5,000 PLN (amount or limit, all products) |

**PD from BIK** — a logistic curve fixed by two anchors: PD(400) = **12.5 %**, PD(560) = **0.5 %**:

```
PD_BIK = 1 / (1 + exp(-(α + β · S)))       S = min(BIK score, 560)
β = (logit(0.005) − logit(0.125)) / (560 − 400) = −0.020921
α = logit(0.125) − β · 400                     =  6.422577
logit(p) = ln(p / (1 − p))
```

| BIK score | 400 | 430 | 460 | 490 | 520 | 540 | 560 |
|---|---|---|---|---|---|---|---|
| PD_BIK | 12.50 % | 7.09 % | 3.91 % | 2.13 % | 1.15 % | 0.76 % | 0.50 % |

### 3.2 ML model PD

The XGBoost model (168 features, out-of-time Gini 0.581) gives **PD_ML**. It is the second opinion on the bureau score.

| Rule | Code | Result |
|---|---|---|
| PD_ML > **25 %** | SC_002 → **RS_005** | REJECT (`RJ_RISK`) — model knock-out regardless of BIK |
| PD_ML unavailable | FLT_001 | PD from BIK only + MANUAL REVIEW |
| \|logit(PD_BIK) − logit(PD_ML)\| > **2.0** (e.g. PD_BIK 0.5 % vs PD_ML 3.6 %) | TR_003 | MANUAL REVIEW — the two scores disagree strongly |

### 3.3 Internal PD (scorecard)

All risk factors are combined in log-odds, so they add up:

```
logit(PD_INT) = 0.7 · logit(PD_BIK) + 0.3 · logit(PD_ML) + Σ adjustments
```

| Factor | Adjustment (log-odds) | Why |
|---|---|---|
| Income source: UoP / pension | 0 / −0.10 | stable, verifiable |
| Mandate contract / company | +0.15 | income volatility |
| Sole trader (JDG) / rental | +0.20 | income volatility |
| Foreign income | +0.35 | FX and verification risk |
| Tenure < 12 months | +0.25 | probation / early-employment risk |
| Cash salary (UoP) | +0.30 | weaker verification |
| Age < 25 / age ≥ 60 | +0.20 / +0.10 | thin history / income transition |
| Existing client, approved before, no rejection | −0.20 | proven repayment |
| Existing DSTI (before the new loan) > 30 % | +0.20 | already leveraged |
| Thin file (no BIK score): ML weight 1.0 | +0.30 | no bureau evidence |

+0.20 log-odds ≈ PD × 1.2 at these PD levels; the adjustments are deliberately small so that the BIK score stays the dominant driver.

**PD ceiling:** PD_INT > **12.5 %** → SC_003 → **RS_001** REJECT (`RJ_RISK`). No exception, no counter-offer. Only a BYPASS (whitelisted client) can route it to manual review, decided by the approver.

### 3.4 Internal score

The internal PD is published as a points score (higher = better), so that analysts and segments use one familiar scale:

```
IS = 600 − (40 / ln 2) · (logit(PD_INT) − logit(2 %))      clamped to 300–900
```

- **600 points = PD 2 %**; every **40 points doubles the odds** of repaying (PDO = 40).
- Minimum accepted score = the score equivalent of PD 12.5 % = **488**.

### 3.5 Segments and maximum amounts

Three segment families, each with **two tiers** — a higher and a lower maximum amount. The tier is chosen by the internal score; the client gets the most the tier **and** affordability allow (3.7).

| Segment | Internal score | ≈ PD_INT | Max amount | Max total unsecured exposure¹ | LTI max | DTI max | DSTI cap | STP up to |
|---|---|---|---|---|---|---|---|---|
| **Sigma high** | ≥ 650 | ≤ 0.85 % | **250,000** | 300,000 | 1.5 | 2.0 | 60 % | 120,000 |
| **Sigma low** | 625 – 649 | ≤ 1.31 % | **200,000** | 250,000 | 1.4 | 1.8 | 60 % | 100,000 |
| **Alpha high** | 600 – 624 | ≤ 2.00 % | **150,000** | 180,000 | 1.2 | 1.5 | 50 % | 70,000 |
| **Alpha low** | 570 – 599 | ≤ 3.32 % | **100,000** | 120,000 | 1.0 | 1.3 | 50 % | 50,000 |
| **Beta high** | 530 – 569 | ≤ 6.42 % | **50,000** | 60,000 | 0.8 | 1.0 | 40 % | 25,000 |
| **Beta low** | 488 – 529 | ≤ 12.5 % | **25,000** | 30,000 | 0.5 | 0.8 | 40 % | 10,000 |
| *below Beta low* | < 488 | > 12.5 % | — | — | — | — | — | **REJECT RS_001** |

¹ All unsecured debt after the new loan (existing loans + credit limits + new amount), including credit this bank already granted the client (remaining loan balance, card / overdraft limit), which the bureau report may not yet show. Bank-wide maximum: **300,000 PLN**; it is never exceeded, also not through a bypass exception.
Amounts in PLN. "STP up to" = the largest amount approved without a human (above it → TR_002).

**Thin file** (no BIK history): best possible segment is **Alpha low**; TR_004 for an amount or credit limit above 5,000 PLN, any product.

**Product availability by segment**

| Product | Amount | Term | APR | Sigma | Alpha | Beta |
|---|---|---|---|---|---|---|
| Cash loan | 1,000 – 250,000 | 6 – 120 m | 14.4 % | ✓ | ✓ | ✓ |
| Consolidation loan | 5,000 – 250,000 | 12 – 120 m | 12.9 % | ✓ | ✓ | ✓ |
| Overdraft | 500 – 30,000 | 12 m (renewable) | 14.4 % (revolving) | ✓ | ✓ | ✓ |
| Credit card | 500 – 50,000 | 12 m (renewable) | 14.4 % (revolving) | ✓ | ✓ | ✓ |
| 0 % instalment loan | 300 – 30,000 | 3 – 36 m | 0 % | ✓ | ✓ | ✓ |
| BNPL | 50 – 3,000 | 1 – 3 m | 0 % | ✓ | ✓ | ✗ → RS_004 |

Amount or term outside the product range is refused at intake (422, see *Intake validation*); in the engine it remains PR_001 (REJECT, `RJ_ELIG`). Consolidation without any debt to repay → PR_001.

**Assessment by product type** (simplified assessment for revolving and purchase-financing products, as KNF Recommendation T allows for instalment loans):

| Type | Products | Monthly burden I used in DSTI / residual income | LTI | DTI, DSTI, residual income, exposure, segment max |
|---|---|---|---|---|
| LOAN | Cash loan, consolidation | annuity at the product APR | applied | applied |
| REVOLVING | Credit card, overdraft, BNPL | **5 % of the limit / amount** | not applied | applied |
| INSTALMENT | 0 % instalment loan | amount / term | not applied | applied |

Existing card and overdraft limits always count in EDS at 5 % of the limit.

### 3.6 Affordability formulas

| Symbol | Definition |
|---|---|
| **NI** | Net monthly income = **min(verified, declared)** — income read by the system (6-month window, AIS / documents) is never used above the client's declaration; the declared figure alone is used only at pre-screen |
| **h** | Income haircut: UoP, pension 1.0 · mandate 0.9 · JDG, company, foreign 0.8 · rental 0.7 |
| **NI_adj** | NI × h — the income the bank relies on |
| **LC** | Living cost = **max(costs declared by the client, 1,500 + 1,100 for the first dependent child + 300 for each next child) + rent**. The client must declare household costs without rent and instalments (mandatory field); the bank never uses less than 1,500 PLN plus 1,100 for the first dependent child and 300 for each next one. Housing (mandatory): own home or living with family → no rent; rented → + rent declared by the client. Example: 1 adult + 2 children, own home → 2,900; the same household renting for 1,800 → 4,700 |
| **EDS** | Existing debt service = **max(bureau, client's declaration)**: bureau = Σ instalments of loans kept + 5 % × Σ credit limits (cards, overdrafts); declaration = loan instalments the client entered (without cards / overdrafts; for consolidation the repaid instalments are deducted) + 5 % × credit card and overdraft limits the client entered (revolving products only). Both fields mandatory, 0 if none |
| **ED** | Existing unsecured debt = Σ balances of loans kept + max(bureau limits, declared card and overdraft limits) |
| **I(A, n)** | Instalment of the new loan: annuity `A · r / (1 − (1 + r)^−n)`, r = APR / 12; 0 % instalment loan `A / n`; card, overdraft, BNPL `5 % × A` |
| **B** | Residual-income buffer = 300 + 100 per child |

For **consolidation**, debts being repaid are removed from EDS and ED.

**Consolidation choice (client portal, stage 1).** After authorizing the BIK check on that screen, the client sees their open liabilities from the bureau report — type, remaining amount, instalment, remaining term — and ticks the ones the new loan repays; they never see the payment history, delays or the score. Rules, enforced by the API:
- at least one debt (an application without a choice is refused at once with 422, before documents); only debts of this client; a **mortgage cannot be consolidated** (secured on property);
- the loan amount must cover the chosen balances; the client types the **extra cash** they want on top (amount = chosen balances + extra cash);
- **300,000 PLN bank maximum:** the debts kept + the new loan may not exceed it. The client must tick enough debts to stay within it (otherwise the portal does not let them continue, and the engine rejects: HS_013 if the kept debts alone reach 300,000, else AF_005); extra cash is offered only within the remaining room — none if the debts already fill it;
- a chosen card / overdraft is repaid and **closed**: its limit leaves EDS and exposure;
- the client sees the **minimum repayment they really pay** on a card / overdraft (to compare with the new instalment); the engine keeps the bank's burden of 5 % of the limit (EDS above), and staff see that burden;
- the analyst may cut the amount (4.3b) but never below the chosen balances; the engine makes no counter-offer below them either.

**Mortgages** count in EDS (instalment) but not in the unsecured exposure (ED / DTI), because they are secured on property.

**Credit history view (staff only).** The case shows every credit of the last 5 years, including repaid ones, the payments month by month and every delay. Served only to risk analysts / approvers; the client endpoint returns open debts only (tested).

| Ratio | Formula | Limit | Code |
|---|---|---|---|
| **Payment capacity** | PC = NI_adj − LC − EDS | informational (shown to analyst) | — |
| **DSTI** (debt service to income) | (EDS + I) / NI_adj | min(income band, segment cap); income band: < 3,000 → 40 %, < 6,000 → 50 %, ≥ 6,000 → 60 % | AF_001 |
| **DTI** (debt to income) | (ED + A) / (12 · NI_adj) | segment DTI max | AF_002 |
| **LTI** (loan to income) | A / (12 · NI_adj) | segment LTI max (loans only) | AF_003 |
| **Residual income** | NI_adj − LC − EDS − I | ≥ B | AF_004 |
| **Exposure** | ED + A | segment exposure cap (≤ 300,000) | AF_005 |
| **Segment maximum** | A | segment max amount | AF_006 |

### 3.7 Maximum amount (what the client can get)

```
I_max = min( DSTI_limit · NI_adj − EDS ,  NI_adj − LC − EDS − B )
PV(I, APR, n) = I · (1 − (1 + r)^−n) / r        (0 % instalment: I · n; card, overdraft, BNPL: I / 5 %)

C1 = product max
C2 = segment max amount
C3 = min(segment exposure cap, 300,000) − ED
C4 = LTI_max · 12 · NI_adj        (loans only; other products: no C4)
C5 = DTI_max · 12 · NI_adj − ED
C6 = PV(I_max, APR, n)

A_max(n) = floor_100( max(0, min(C1, C2, C3, C4, C5, C6)) )
```

`floor_100` rounds down to full 100 PLN. The engine (`policy.py`, `max_amount`) implements exactly C1–C6; the binding constraint is shown to the analyst.

The engine computes **A_max at the requested term** and **at the product's maximum term**, and stores both, so the analyst sees which limit binds.

**Decision on the amount (binary):**

1. All AF_001–AF_006 pass → requested amount and term accepted.
2. Otherwise **counter-offer**, in this order:
   a. same amount, the shortest longer term that passes everything (`LONGER_TERM`);
   b. A_max at the requested term, if ≥ product minimum (`LOWER_AMOUNT`);
   c. A_max at the maximum term, if ≥ product minimum (`LOWER_AMOUNT`). For a consolidation the floor is the sum of the chosen debts instead of the product minimum, when higher.
3. Otherwise REJECT: **RS_006** if 0 < A_max < product minimum, **RS_003** if A_max = 0 (`RJ_AFF`).

**Payment capacity, DSTI, DTI, LTI, residual income, exposure and the segment maximum are never exceeded** — not by an analyst, not by an exception. The client who received a counter-offer may **authorize** it (it is re-evaluated; triggers still apply) or **reject** it (case closed, no cooling-off). There is no route that sends the original amount to an analyst.

### 3.8 Worked example

Cash loan 80,000 PLN / 60 m; UoP 7,000 PLN declared and verified, 36 months tenure; 2 adults + 1 child, own home, declared costs 1,000, declared loan instalments 450, declared card limits 5,000; one loan (balance 12,000, instalment 450), one card limit 5,000; BIK 540; PD_ML 2 %.

| Step | Calculation | Result |
|---|---|---|
| PD_BIK | 1 / (1 + e^−(6.4226 − 0.020921·540)) | 0.76 % |
| PD_INT | logit⁻¹(0.7·logit(0.76 %) + 0.3·logit(2 %)) | 1.02 % |
| Score | 600 − 57.7·(logit(1.02 %) − logit(2 %)) | **640 → Sigma low** |
| NI_adj, LC, EDS, ED | min(7,000 verified, 7,000 declared) · 1.0; max(declared 1,000; 1,500 + 1,100); max(bureau 450 + 5 % · 5,000; declared 450 + 5 % · 5,000); 12,000 + max(5,000; 5,000) | 7,000; 2,600; 700; 17,000 |
| I(80,000; 60) | annuity at 14.4 % | 1,878 |
| DSTI / DTI / LTI | 2,578 / 7,000; 97,000 / 84,000; 80,000 / 84,000 | 36.8 % ✓ · 1.15 ✓ · 0.95 ✓ |
| Residual income | 7,000 − 2,600 − 700 − 1,878 | 1,822 ≥ 400 ✓ |
| A_max | min(250k, 200k, 250k − 17k, 1.4 · 84k, 1.8 · 84k − 17k, PV(3,300; 60)) | **117,600** (LTI binds) |
| Routing | 80,000 ≤ Sigma low STP 100,000, no trigger | **APPROVE (STP)** — the same request for 110,000 would get TR_002 → MANUAL, approver |

---

## Layer 4 — Routing, exceptions & governance

### 4.1 Trigger codes (MANUAL REVIEW)

The engine approves automatically **only** when there is no trigger code. Any trigger sends the case to the public analyst queue.

| Code | Trigger | Analyst checks |
|---|---|---|
| DQ_003 | Applicant geolocated outside Poland | identity, reason for being abroad |
| DQ_005b | Bureau error (BIK, BIG, KRD or CRIF) on an amount > 10,000 PLN | manual bureau query |
| TR_013 | More than 2 exceptions on one case (EX_04) | approver decision |
| FLT_001 | ML model score unavailable | decision on BIK-only PD |
| FLT_002 | BIK score outside the valid scale | re-pull the report |
| RF_001 | Politically exposed person | source of funds, enhanced due diligence; approver decision |
| VEL_001 | ≥ 3 applications in the last 30 days | over-borrowing, fraud |
| TR_002 | Amount above the segment's STP limit | full underwriting of documents |
| TR_003 | BIK and ML scores disagree strongly | which score is right; recent events |
| TR_004 | No BIK history, amount or limit > 5,000 PLN (all products, incl. overdraft and card limits) | income stability, bank statements |
| TR_006 | Cash-paid salary | ZUS + employer certificate (EX_01) |
| TR_007 | Final instalment at age 70–75 **and** amount > 10,000 PLN (up to 10,000 PLN: no trigger, normal rules) | income continuity |
| TR_008 | Whitelisted client (BYPASS) — policy would reject. Clients are put on the whitelist (or the blacklist, which only the approver can lift) in **Client lists**, before they apply; every change is kept (append-only) | justification; approver decision |
| TR_014 | Gambling, crypto or frequent trading on the account (thresholds in Layer 2) | statement review, source of funds (EX_03) |
| TR_015 | ≥ 3 new loans / credit lines in 90 days | over-borrowing, purpose |
| TR_016 | 1–2 payday loans in 90 days | reason, repayment, liquidity |
| TR_017 | Employer / own business not found in the register, or register unavailable | KRS / CEIDG extract, employer certificate (EX_02) |
| TR_018 | Older serious past delay in the 5-year history | Analyst reads the payment history in the case (Liabilities & credit history) and the reason for the delay |
| TR_019 | Past delay under 30 days in the 5-year history | Payment history in the case: one-off or repeated, how long ago |

### 4.2 Exception catalogue

Since 2.1 exceptions are **documentary / verification exceptions only**: they let an analyst accept an alternative proof where the standard proof is missing. **No exception exists for payment capacity, DSTI, DTI, LTI, residual income, exposure or the segment maximum** — these limits are never exceeded. Approval with an exception requires a written justification (≥ 10 characters, stored in the audit log).

| Code | Exception | Raised by | Min. level |
|---|---|---|---|
| EX_01 | Cash salary: ZUS certificate + employer certificate accepted instead of account history | TR_006 | 1 |
| EX_02 | Employer / business not confirmed in the register: KRS / CEIDG extract or employer certificate accepted | TR_017 | 2 |
| EX_03 | Behavioural risk on the account accepted after statement review (gambling, crypto, trading) | TR_014 | 2 |
| EX_04 | More than 2 exceptions on one case | 3 of EX_01–EX_03; raises TR_013 | 4 |

**Never exceptionable:** all affordability limits (AF_001–AF_006), excessive payday loans (BH_001), employer suspended / closed (HS_011), shorter tenure or income history (HS_010, HS_012), Layer 0–2 rules (data, hard stops, fraud), BIK < 400, PD_INT > 12.5 %, PD_ML > 25 %, product range (PR_001), BNPL in Beta (RS_004). Rules that cannot be excepted can be overridden only by BYPASS (whitelist), and only for RS_001–RS_006, HS_003, HS_004, HS_007, HS_010, HS_014 — never for fraud, sanctions, bankruptcy or the blacklist, and never above the bank maximum of 300,000 PLN total unsecured exposure (HS_013, or AF_005 failing behind RS_003 / RS_006).

### 4.3 Delegation of authority (DoA)

For simplicity the bank has **two roles**:

| Level | Role | Decides | Does not |
|---|---|---|---|
| 1 | **Risk analyst** | Analyses every case sent to manual review: verifies documents, requests more, writes notes, may cut the amount or shorten the term (4.3b). Issues a **recommendation to approve for any amount**. **Rejects** a case (with a basic reason for the client) | give an approval |
| 2 | **Risk approver** | Gives **every approval** of a manual case, whatever the amount. On each recommendation: **approve**, **reject** (basic reason for the client + note) or **return to the analyst** (note on what to check; the case goes back to the same analyst). May also **claim and analyse a case** and then approve or reject it alone. Reviews the quality-control sample and sets its rate | — |

The engine's required level (exposure above 50,000 PLN, exceptions, PEP, BYPASS → level 2) is kept on the case as information for the approver; since every manual approval goes to the risk approver, it no longer changes the path. There is **no escalation**. Approval also requires all required documents to be `VERIFIED`. Rejection requires a note (≥ 10 characters).

### 4.3a Analyst path and approver (four-eyes principle)

| Step | What happens | Who |
|---|---|---|
| 1. Claim | Case taken from the public queue (status `IN_REVIEW`) | Analyst with status *Available* |
| 2. Verify | Every required document reviewed (`VERIFIED` / `REJECTED`); additional documents may be requested from the client (status `WAITING_FOR_ADDITIONAL_DOCUMENTS`). The client sees the requested list (*requested* / *uploaded*) and can send the case back only with at least one requested file or a written explanation in the case messages | Analyst / client |
| 3. Internal notes | Findings recorded in the case (e.g. phone call to the employer). Notes are **internal** — never shown to the client — and audited | Any analyst |
| 4. Decision | Recommend approval (any amount) or reject | Risk analyst |
| 5. Approval | Every recommendation waits in status `AWAITING_SECOND_APPROVAL`. The **risk approver** approves, rejects (with the client reason) or returns it to the analyst (`IN_REVIEW`, note required, audited as `RECOMMENDATION_RETURNED`) | Risk approver |
| 6. Client message | Approval: amount and term. Rejection: the **basic reason** chosen by the analyst (4.5), without rule details | System |

Every step is written to the append-only audit log (`APPROVAL_RECOMMENDED`, `APPROVAL_CONFIRMED`, `NOTE_ADDED`, `CASE_RESOLVED`).

### 4.3b Analyst adjustment of the terms

The analyst working on the case may change the terms **only downwards**: a lower amount (or limit) and / or a shorter term, never above what the client requested and never below the product minimum; for revolving products (overdraft, credit card) only the limit changes.

| Rule | Detail |
|---|---|
| Recalculation | Every change is evaluated by the policy engine on the stored application (same rules, same data): instalment, DSTI, DTI, LTI, remaining income, engine result and required authority. The analyst sees the result live before applying it |
| Limits | The new terms must still meet every affordability limit (DSTI, DTI, LTI, income left after costs). The screen shows *Fits every limit* or *Breaks a limit*; terms that break a limit **cannot be applied** (the engine refuses to save them), so a case is never approved above a limit |
| Authority | The engine's required level is recomputed and shown to the approver; the approval itself is always the risk approver's |
| Audit | `TERMS_ADJUSTED` with the old and new amount and term, instalment, DSTI and DTI; the client's original request is kept with the case |
| Client | The approval message states the approved amount and term |

### 4.4 Rejection codes (complete list)

| Code | Layer | Reason | Client reason |
|---|---|---|---|
| DQ_005 | 0 | Bureau error, amount ≤ 10,000 (AUTO_CLOSE) | RJ_TECH |
| HS_001 | 1 | Age | RJ_ELIG |
| HS_002 | 1 | Residency | RJ_ELIG |
| HS_003 | 1 | Current BIK arrears | RJ_BIK |
| HS_004 | 1 | Chronic arrears (36 m) | RJ_BIK |
| HS_005 | 1 | Collection / debt sale / litigation | RJ_BIK |
| HS_006 | 1 | Consumer bankruptcy (5 y) | RJ_BIK |
| HS_007 | 1 | BIG / KRD negative entry | RJ_BIG |
| HS_008 | 1 | Sanctions / AML | RJ_GEN |
| HS_009 | 1 | Income source / payment channel | RJ_ELIG |
| HS_010 | 1 | Tenure below minimum | RJ_ELIG |
| HS_011 | 1 | Employer / own business suspended or closed | RJ_ELIG |
| HS_012 | 1 | Verified income history < 6 months | RJ_ELIG |
| HS_014 | 1 | Recent serious delay (90+ days in 24 months / 30+ days in 12 months) | RJ_BIK |
| HS_013 | 1 | Unsecured debt kept ≥ 300,000 PLN (bank maximum; for a consolidation: the debts it does not repay) | RJ_AFF |
| CP_001–CP_004 | 1 | Cooling-off period | RJ_COOL |
| CP_005 | 1 | Blacklisted client | RJ_GEN |
| FR_001–FR_003 | 2 | Document tampering, data mismatch, VPN | RJ_GEN |
| BH_001 | 2 | Excessive payday loans (≥ 3 in 90 days) | RJ_RISK |
| RS_001 | 3 | Internal PD > 12.5 % (below Beta low) | RJ_RISK |
| RS_002 | 3 | BIK score < 400 | RJ_BIK |
| RS_003 | 3 | No payment capacity | RJ_AFF |
| RS_004 | 3 | Product not available for the segment | RJ_RISK |
| RS_005 | 3 | ML model PD > 25 % | RJ_RISK |
| RS_006 | 3 | Maximum amount below the product minimum | RJ_AFF |
| PR_001 | 3 | Amount / term outside product range | RJ_ELIG |

HOLD codes (fixable, no rejection): DQ_001, DQ_002, DQ_004, DQ_008.

### 4.5 Client messages

Client messages comply with the Consumer Credit Act (art. 9 — information about the database check that caused the refusal) and GDPR art. 22 (automated decision: right to human intervention, to express a view and to contest).

| Reason code | Message to the client |
|---|---|
| RJ_BIK | "We cannot grant the credit based on information from the Credit Information Bureau (BIK). You can obtain your BIK report free of charge." |
| RJ_BIG | "We cannot grant the credit based on information from an economic information bureau (BIG/KRD). You may request the data from the bureau." |
| RJ_AFF | "Your current income and obligations do not allow us to grant the requested credit safely." |
| RJ_RISK | "Your application does not meet our credit risk criteria." |
| RJ_ELIG | "Your application does not meet the eligibility criteria (age, residency, income source or employment period)." |
| RJ_COOL | "A new application can be submitted after {date}." |
| RJ_GEN | "We are unable to grant the credit." |
| RJ_TECH | "A technical error occurred and we are already working on it. Please submit a new application tomorrow." |

Every automated refusal also carries: *"This decision was made automatically. You have the right to obtain human intervention, to express your point of view and to contest the decision — reply in the application chat."*

**Analyst refusals.** The analyst must choose one basic reason (RJ_AFF, RJ_BIK, RJ_BIG, RJ_RISK, RJ_ELIG, RJ_GEN); the client receives that message plus: *"This decision was made by a credit analyst. You may reply in the application chat to request an explanation of the creditworthiness assessment."* The analyst's justification and notes stay internal. A detailed explanation is given only on the client's request (art. 70a Banking Law).

### 4.6 Quality control of automatic decisions

| Item | Rule |
|---|---|
| Population | Decisions made by the engine without an analyst: STP approvals (incl. accepted counter-offers) and automatic rejections. Technical closures (DQ_005) are excluded |
| Sampling rate | **5 %** by default; set by the approver in the *Quality control* tab; every change is audited |
| Draw | Deterministic and uniform: a hash of the application id below the rate. Reproducible, cannot be picked by hand |
| Reviewer | Analyst or approver. Sampled cases wait in the **QC inbox** in the *Quality control* tab and are never assigned automatically: a reviewer takes a case, analyses it and can put it back |
| Result | Not a credit decision: an assessment whether **the system worked correctly** (yes / no), always with a justification ≥ 10 characters; *no* also needs a finding category (data, policy rule, affordability, fraud signal, other) |
| Use | Agreement rate is shown on the dashboard; disagreements feed policy and model reviews (Appendix F) |

### 4.7 Portfolio dashboard

The dashboard shows, live from the database: number of applications, approval rate, straight-through share, share sent to analysts, open queue, QC agreement; the route of every application; model PD by route; volume per day; approval rate by segment; decisive rules of automatic rejections; analyst triggers; reasons given to clients; analyst work (decisions, overrides, four-eyes approvals, median time to decision); product mix. **Every figure states its definition and the number of applications behind it**, and every chart has a data table.

---

## Appendix A — Every situation and the engine's answer

| # | Situation | Answer |
|---|---|---|
| 1 | Missing field or consent | HOLD DQ_001 |
| 2 | PESEL ≠ birth date / sex | HOLD DQ_002 |
| 3 | Income window stale | HOLD DQ_004 |
| 4 | Bureau down, ≤ 10,000 PLN | AUTO_CLOSE DQ_005, retry tomorrow |
| 5 | Bureau down, > 10,000 PLN | MANUAL DQ_005b |
| 6 | Any Layer 1 hard stop | REJECT (HS_xxx), 30-day cooling-off |
| 7 | Inside cooling-off / blacklisted | REJECT CP_xxx |
| 8 | Fraud signal | REJECT FR_xxx, no detail disclosed |
| 9 | BIK < 400 | REJECT RS_002 |
| 10 | BIK score corrupted | MANUAL FLT_002 (thin-file rules) |
| 11 | No BIK history | ML-only PD + 0.30, max Alpha low, MANUAL TR_004 above 5,000 |
| 12 | ML unavailable | BIK-only PD, MANUAL FLT_001 |
| 13 | ML PD > 25 % | REJECT RS_005 |
| 14 | BIK and ML disagree | MANUAL TR_003 |
| 15 | PD_INT > 12.5 % | REJECT RS_001 |
| 16 | Product not offered in segment | REJECT RS_004 |
| 17 | Amount / term outside product | REJECT PR_001 |
| 18 | Everything passes, amount ≤ segment STP limit, no trigger | **APPROVE (STP)** |
| 19 | Everything passes, amount > STP limit | MANUAL TR_002 |
| 20 | A limit fails but a longer term fits | COUNTER_OFFER (longer term) |
| 21 | A limit fails, a lower amount fits | COUNTER_OFFER (A_max) |
| 22 | No counter-offer possible | never an exception — RS_003 / RS_006 |
| 23 | No capacity at all | REJECT RS_003 |
| 24 | Capacity below product minimum | REJECT RS_006 |
| 25 | Client authorizes counter-offer | re-evaluated → APPROVE or MANUAL |
| 26 | Client rejects counter-offer | WITHDRAWN, no cooling-off |
| 27 | Client wants the original amount reviewed by a person | not available for amounts; GDPR art. 22 review of a refusal via the chat |
| 28 | Whitelisted client would be rejected (bypassable code) | MANUAL TR_008, level ≥ 3 |
| 29 | PEP | MANUAL RF_001, level ≥ 3 |
| 30 | Final instalment at 70–75 | amount ≤ 10,000 PLN: no trigger, normal rules · amount > 10,000 PLN: MANUAL TR_007 |
| 31 | Tenure below the minimum (any) | REJECT HS_010 (stage 1 and full) |
| 32 | Cash salary (UoP) | MANUAL TR_006 + EX_01 |
| 33 | Velocity | MANUAL VEL_001 |
| 34 | Analyst below required authority | approval blocked → ESCALATE |
| 35 | Documents not verified | approval blocked |
| 36 | Analyst needs more documents | WAITING_FOR_ADDITIONAL_DOCUMENTS + chat |
| 37 | More than 2 exceptions | MANUAL TR_013 + EX_04, approver |
| 38 | Employer NIP invalid / missing | HOLD DQ_008 |
| 39 | Employer / JDG suspended or closed | REJECT HS_011 |
| 40 | Employer not found / register down | MANUAL TR_017 + EX_02 |
| 41 | Income on the account < 6 months | REJECT HS_012 |
| 42 | 1–2 payday loans / ≥ 3 payday loans in 90 days | MANUAL TR_016 / REJECT BH_001 |
| 43 | Gambling, crypto or frequent trading | MANUAL TR_014 + EX_03 |
| 44 | ≥ 3 new credits in 90 days | MANUAL TR_015 |
| 45 | Credit card / overdraft / BNPL | burden 5 % of limit, no LTI, all other limits apply |
| 46 | Client rejects the consents screen | application not created, nothing is queried |

## Appendix E — Legal and regulatory compliance review (2026-12-21)

> **Dated review (21 December 2026, policy `retail-2.0`).** It has not been repeated for `retail-2.1`–`retail-2.5`; those versions tightened affordability, added intake validation and the four-eyes path, and are described in the body of this document.

Review of policy `retail-2.0` against Polish law and KNF Recommendation T. **Status: desk review for a portfolio project — not legal advice; a bank would need sign-off from Compliance and Legal.** Where the source text could not be read, the item is marked *to verify* rather than assumed.

| # | Requirement | Source | Policy | Status |
|---|---|---|---|---|
| 1 | Maximum interest = 2 × (NBP reference rate + 3.5 pp) = **14.5 %** at reference rate 3.75 % | Civil Code art. 359 §2¹; RPP decision Dec 2026 | Cash loan was 14.9 % → **lowered to 14.4 %**; cards / overdrafts 14.4 %; consolidation 12.9 %; 0 % products. Parameter `MAX_NOMINAL_RATE`, test fails if any product exceeds it | **Fixed** |
| 2 | Cap on non-interest costs | Consumer Credit Act art. 36a | No fees or commissions in the demo products (`NON_INTEREST_COSTS = 0`) | Compliant |
| 3 | Creditworthiness assessment before granting; refusal if negative | Banking Law art. 70; Consumer Credit Act art. 9 | Layers 0–3, verified income, A_max; no approval without passing AF_001–AF_006 or a catalogued exception | Compliant |
| 4 | Information which database caused the refusal | Consumer Credit Act art. 9 ust. 3 | RJ_BIK, RJ_BIG messages name the bureau | Compliant |
| 5 | Free written explanation of the creditworthiness assessment, also for automated assessments | Banking Law art. 70a, art. 105a ust. 1a; Consumer Credit Act art. 10 ust. 2 | Added to every automated refusal message; decision stores every rule, score factor and limit, so the explanation can be produced | **Fixed** (message) |
| 6 | Automated decision: human intervention, express view, contest | GDPR art. 22 | Message + chat; client can request individual review; analyst queue | Compliant |
| 7 | DtI / DSTI limits set by the bank; historically recommended ≤ 50 % (income ≤ average wage) and ≤ 65 % (above) | KNF Recommendation T (2010, amended 2013) | DSTI 40 % / 50 % / 60 % by income band, capped by segment (40–60 %) — at or below the historical KNF levels | Compliant (conservative) |
| 8 | Income verification on documents / reliable sources | Recommendation T; Consumer Credit Act art. 9 | 6-month verified window, AIS or documents, FR_002 mismatch check, haircuts for volatile income | Compliant |
| 9 | Use of credit bureau data | Recommendation T; Banking Law art. 105 | BIK, BIG, KRD, CRIF checked before every decision; consents DQ_001 | Compliant |
| 10 | Maximum maturity of consumer credit (some sources mention 8 years / 96 months) | Recommendation T — **official text not retrieved** | Cash and consolidation loans up to 120 months | **To verify** against the KNF text; if confirmed, set term_max to 96 |
| 11 | Scoring model documentation, validation and monitoring | Recommendation T; **Recommendation W** (model risk) | Appendix F: model inventory and tier, independent validation, monitoring KPIs with thresholds, annual revalidation, change control | Compliant (procedure defined) |
| 17 | Behavioural data from the account used for assessment | GDPR art. 6, 22; Banking Law art. 105a | Only with AIS consent; patterns are routed to a human (TR_014–TR_016) except excessive payday loans (BH_001, clear over-indebtedness signal) | Compliant |
| 18 | Affordability limits not exceeded by exceptions | Rec. T (prudent assessment), Consumer Credit Act art. 9 | No exception for DSTI / DTI / LTI / residual income / exposure since 2.1 | Compliant |
| 12 | PEP: enhanced due diligence, senior-management approval | AML Act (art. 46) | RF_001 → manual review, decided by the **approver** | **Fixed** (conservative interpretation) |
| 13 | Consumer credit limit of the Act | Consumer Credit Act art. 3 (255,550 PLN; 437,700 PLN under CCD2) | Bank maximum exposure 300,000 PLN; products up to 250,000 PLN — within the Act's scope | Compliant |
| 14 | Age criteria must be risk-justified, not discriminatory | Equal-treatment rules | 18 at application, 75 at maturity, justified by repayment horizon; TR_007 is a review, not a refusal | Compliant |
| 15 | CCD2 (Directive 2023/2225) — applies from 20 Nov 2026; Polish act (draft UC171) not yet adopted | CCD2 | Already met: assessment on real financial situation, right to human review, explanations, BNPL assessed like other credit | Monitor the Polish act |
| 16 | Sandbox | — | No real bureau, AIS or identity is queried; all data synthetic | n/a |

## Appendix F — Model risk management (KNF Recommendation W)

Applies to every model used in a decision: **M1** ML default model (XGBoost, 168 features), **M2** PD_BIK curve, **M3** internal scorecard (PD_INT, score, segment cut-offs), **M4** affordability parameters (haircuts, living costs, DSTI bands).

| Area | Rule |
|---|---|
| Inventory and tier | Each model has an owner, purpose, version, data and limits. M1 and M3 are **tier 1** (drive the decision); M2, M4 tier 2. |
| Development standard | Out-of-time sample, documented features, no protected attributes (sex, nationality) as model inputs; explanation of every score (SHAP for M1, factor list for M3). |
| Independent validation | Before first use and after every material change, by a person not involved in development: discrimination, calibration, stability, benchmark, conceptual soundness, implementation test (replay of decisions). |
| Monitoring (monthly) | Gini / AUC per segment (amber < 0.05 drop, red < 0.10 drop); PSI of score and top-20 features (amber ≥ 0.10, red ≥ 0.25); calibration: observed vs expected default rate per segment (binomial test, red p < 0.01); override rate and analyst share (amber > 25 %); STP default rate. |
| Annual revalidation | Full revalidation every 12 months for tier 1, every 24 months for tier 2. |
| Red status | Model owner reports to the risk committee within 10 business days; remediation plan; tighter cut-offs or manual review until fixed. |
| Change control | Material change (new features, re-fit, cut-offs) = new `POLICY_VERSION` / model version, validation and committee approval; the version is stored with every decision. |
| Human oversight | Every automatic refusal can be reviewed by a person on request (GDPR art. 22) and explained (Banking Law art. 70a). |

In this project: model version and policy version are stored on every decision; the routing test (Appendix B) and the consistency tests (`tests/test_consistency.py`) act as the implementation test.

### F.1 Champion / challenger

| | Champion: XGBoost | Challenger: points scorecard |
|---|---|---|
| Role | Model PD used by the policy (30 % weight in the internal PD) | Benchmark shown to the analyst; does not drive decisions |
| Build | Gradient-boosted trees, 168 features, SHAP reason codes | Coarse classing (monotone WoE, 2–6 bins of ≥ 5 % + missing bin), IV ≥ 0.02, data-availability and stability filters, WoE correlation < 0.6, logistic regression, 14 features; points: 600 = odds 50:1, 20 points double the odds |
| Out-of-time Gini (same split) | 0.581 | 0.472 |
| Score PSI train → out-of-time | 0.062 (stable) | 0.009 (stable) |
| Riskiest 10 %: predicted vs actual bad rate | 13.1 % vs 14.4 % | 9.9 % vs 11.8 % |

The scorecard is fully explainable (each bin's points can be read off a table) and serves as the fallback model and the reference for validating the champion. Full report: `docs/MODEL_COMPARISON.md`; build: `ml/05_scorecard.py`.

**Feature exclusions (decided on training data only).** `pmtssum_45A` and `birthdate_574D`: the source stopped delivering them — missing share jumps from about 22 % to 99 % from week 40 (data-availability rule: missing share in the last 4 training weeks more than 20 pp above earlier weeks). With `pmtssum_45A` the challenger's score PSI was 0.36 (feature PSI 9.0); without it 0.009.

**Calibration.** In the out-of-time period the bad rate rose from 2.93 % to 3.60 %; both models under-predict the riskiest deciles. Calibration is not adjusted on validation data. Procedure: monthly monitoring of observed vs expected default rate per segment (thresholds above); on a red signal the intercept is recalibrated on the latest matured period and approved as a model change (Appendix C).

**Data finding (resolved 2026-12-21).** The local training data holds only the first chunk of the static application table: 523k of 1.53m applications (the later ones) have none of its fields. The first champion was validated on that later period, so its validation was misleading (Gini 0.336). The champion was retrained on the 1.0m covered applications with a time split inside them (training weeks < 42, out-of-time weeks ≥ 42, 204k applications): Gini 0.581, 168 features, fixed 200 trees (the out-of-time set is not used for early stopping). Routing test after retraining: 17.9 % to analysts (17.3 % before). With the full static table the champion should be retrained again.

## Appendix B — Calibration and routing test

`scripts/routing_test.py` runs a synthetic applicant population (bureau events, income, debt and product mix; BIK correlated with the real ML score) through the real model and engine. Results and the full breakdown: [`docs/ROUTING_TEST.md`](ROUTING_TEST.md).

Calibration decisions taken from the test when policy 2.0 was finalised (21 December 2026; historical figures). Current results for `retail-2.5` are in [`docs/ROUTING_TEST.md`](ROUTING_TEST.md): 18.1 % of 5,000 synthetic applications reach an analyst.
- BIK weight 0.7 / ML 0.3 and Sigma cut-offs 650 / 625 — with 0.6 / 0.4 and 660 / 630 Sigma high was unreachable, because the ML model rarely gives PD below 2 %.
- TR_003 disagreement threshold 2.0 (was 1.5, which sent 1 in 4 analyst cases on noise).
- Living cost (2.1): max(declared, 1,500 + 1,100 first child + 300 each next) + rent, no add-on for other adults; TR_007 only above 10,000 PLN.
- STP limits raised to the values in 3.5 — analyst share fell from 26 % to about 17 %, without loosening any risk or affordability limit.

## Appendix C — Change control

Policy parameters change only via `policy_config.py` with a new `POLICY_VERSION`. The version is stored with every decision, so each decision can be replayed against the rules in force at the time.

## Appendix D — Sandbox (demo environment only)

**Test environment: nothing is queried for real.** BIK, BIG, KRD, CRIF and PSD2/AIS are simulated. Bureau outages (DQ_005 / DQ_005b) are random events in the synthetic population, and a "manual bureau query" means the analyst decides on the simulated data. Identities are generated (valid checksums, not real people); only sample documents from the internal generator can be uploaded.

The demo has no real bureau or AIS connection. `backend/simulation.py` provides:
- a deterministic, mostly clean bureau report per PESEL (BIK score 470–560, loans, limits);
- **about 40 named scenarios** (e.g. `CLEAN_PRIME`, `BETA_SEGMENT`, `SEGMENT_STEP_UP`, `BIK_BELOW_MIN`, `HIGH_PD`, `SCORE_CONFLICT`, `PEP`, `VPN`) that force a specific policy path;
- a simulated AIS transaction analysis (behaviour patterns, months of income) and a simulated business register (status by NIP, forced by scenarios such as `EMPLOYER_CLOSED`, `JDG_SUSPENDED`, `EMPLOYER_UNKNOWN`);
- model inputs drawn from a pool of **real out-of-time feature vectors** (`ml/artifacts/sample_feature_pool.json`), so the ML PD is genuine model output.

`POST /admin/sample-data` (button *Generate 30 sample applications* in the Queue) creates synthetic applications through the real engine; all are flagged **SAMPLE**.

`POST /predict` scores a feature vector with the ML model only (no credit policy) and stores nothing; with `?queue=true` it adds a **SAMPLE** case to the queue for a model demonstration.

The consolidation debt list (`POST /client/liabilities`) follows the same identity rule as an application: a PESEL known to the bank is answered only with its own ID card number.

`scripts/reset_demo.py` rebuilds a clean demo database (old data kept aside, never deleted).
