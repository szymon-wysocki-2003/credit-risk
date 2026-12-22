# Part I — How the system works

## 1. What the system is

The **Credit Risk Decision Engine** simulates the whole lending process of a retail bank, from the client's application to the final decision:

1. The **client** (or an advisor) applies in the client portal.
2. The **decision engine** checks the application against the credit policy in seconds.
3. Most applications are decided automatically: approved, rejected, or answered with a counter-offer.
4. Only applications with a named reason (a *trigger code*) go to a **credit analyst**, who works in the analyst workspace (Queue → Case) within their delegated authority.

Every step is recorded in an append-only audit log.

## 2. Components — what does what

| Component | Where | What it does |
|---|---|---|
| **Client portal** | `/client` (`backend/client.html`) | Application form (identity, product, income, household, consents); document upload; shows the decision, counter-offer (authorize or reject) and the chat with the bank. |
| **Queue** | `/panel` (`backend/panel.html`) | Risk analyst: *My cases* and *Waiting for an analyst* (oldest first); risk approver: *My cases* and *For my approval and waiting cases* (filters: for my approval / new cases); column *What is needed* says what blocks each case; *Claim next*; *Generate 30 sample applications*. |
| **Case** | `/case?id=` (`backend/case.html`) | One application on one screen, in cards. Top: engine recommendation, why (plain language), *Before you can approve*, and eight key-figure cards (amount, instalment, DSTI with its limit bar, income used, money left, PD, max affordable amount, documents verified). *Adjust terms*: amount and term sliders with a live recalculation of instalment, DSTI, DTI, LTI and who approves (Part II, 4.3b). Right: sticky decision panel — *Recommend approval*, Reject (with the basic reason the client sees), Ask for documents, Return to queue; the risk approver sees *Approve*, *Reject* and *Return to the analyst* on recommended cases. Cards: Affordability, Client & employer (incl. blacklist / bypass), Rules (failed rules; all on demand), Model (PD, ML drivers, challenger scorecard), Documents (verify / reject), Account (behaviour), *Liabilities & credit history* (tab Liabilities: open debts with balance, instalment, term and the ones chosen for consolidation; tab Credit history (5 years): all credits incl. repaid, payments month by month, delays — staff-only API `GET /decisions/{id}/liabilities` with `X-User`; for a consolidation the card sits under Adjust terms and compares the replaced and the new instalment; an application whose stored bureau data differs from today's list is marked as older data), Notes & history (internal notes, chat, audit). |
| **Quality control / Client lists / Dashboard** | `/qc`, `/lists`, `/dashboard` | QC sample of automatic decisions; whitelist (bypass) and blacklist by PESEL with history; portfolio figures with definitions and n. |
| **Start page** | `/` (`backend/hub.html`) | Choose the client portal or the analyst workspace; live case counts from the database and the policy version in force. |
| **Navigation** | `backend/nav.js` | Same left menu on every analyst page: *Home* · Queue · Case · Quality control · Client lists · Dashboard; **My status** (Available, Break, Meeting, Training, Admin tasks with today's time; only *Available* may claim cases); *Logged in* total for today (shown once the first status is set); *Signed in as* (demo user switch, sent as `X-User`) and theme. |
| **Application flow** | `backend/applications.py` | Pre-screen on submission → documents → full evaluation → status, chat message to the client, audit entry. Handles counter-offer responses. |
| **Policy engine** | `backend/policy.py` | Pure function: application dossier in, decision out. Implements Layers 0–4 described in Part II. No database, no side effects — every decision can be replayed. |
| **Policy parameters** | `backend/policy_config.py` | Every threshold, limit, segment, exception and message. Changing policy = changing this file + version number. |
| **ML model** | `ml/artifacts` + `backend/main.py` | XGBoost model, 168 features, gives PD_ML and SHAP reason codes ("why is the risk high"). |
| **Bureau simulation** | `backend/simulation.py` | Simulated BIK / BIG / KRD / CRIF report, AIS and business register, and 38 named test scenarios (sandbox only — no real bureau connection). |
| **Sample generator** | `backend/sample_generator.py` | Creates synthetic applications end-to-end through the real engine; every record flagged SAMPLE. |
| **Documents** | `backend/documents.py` | Client uploads only; metadata immutable after upload; analyst verifies or rejects; required set comes from the policy (income source, product, AIS result). |
| **Workflow** | `backend/workflow.py` | Request for additional documents (status WAITING_FOR_ADDITIONAL_DOCUMENTS + automatic chat message), blacklist / bypass, chat. |
| **Audit log** | `backend/db.py` | Append-only table (database triggers block changes and deletes): who did what, when, on which case. |
| **Identity** | `backend/identity.py` | PESEL and ID-card checksum validation; test-identity generator; one client = one PESEL + ID number (no duplicates). |
| **Routing test** | `scripts/routing_test.py` | Runs thousands of synthetic applications through the real model and engine and measures how many reach an analyst. |

## 3. The life of an application

| Step | Who | What happens | Status |
|---|---|---|---|
| 1. Apply | Client / advisor | Chooses the product, sets the amount and term on sliders (indicative instalment, APRC, total to repay; loan purpose for a cash loan), then enters personal, income and household data. For a consolidation loan an extra screen lists the client's open debts (`POST /client/liabilities`: type, remaining amount, instalment, term only); after authorizing the BIK check, the client ticks the ones to repay and sees the totals and the monthly difference; nothing chosen or an amount below the chosen debts is refused (422). Form submitted; identity validated (PESEL, ID card), duplicates blocked; invalid form data (product range, e-mail, phone, names, residency, purpose) is refused at intake with HTTP 422, nothing stored | — |
| 2. Pre-screen | Engine | Layers 0–2 + scoring and segment on declared data. Knock-outs end here, so the client never uploads documents in vain | `AUTO_REJECTED` / `AUTO_CLOSED` / `AWAITING_DOCUMENTS` |
| 3. Documents | Client | Uploads the documents the policy requires for this income source and product | `AWAITING_DOCUMENTS` |
| 4. Full evaluation | Engine | All layers on verified income: affordability ratios, maximum amount, routing | see below |
| 5a. Approve (STP) | Engine | No trigger, amount within the segment's STP limit | `DECIDED` |
| 5b. Counter-offer | Engine → client | Longer term or lower amount; the client authorizes or rejects it; the offer is the maximum affordable and cannot be raised by a review | `OFFER_PENDING` |
| 5c. Reject | Engine | Reason code + legally required message + right to human review | `AUTO_REJECTED` |
| 5d. Manual review | Analyst | Case enters the public queue; an analyst claims it | `NEW` → `IN_REVIEW` |
| 6. Analyst work | Analyst | Verifies documents, may request more (`WAITING_FOR_ADDITIONAL_DOCUMENTS`), recommends approval (any amount) or rejects with a note; the risk approver approves, rejects or returns the case | `AWAITING_SECOND_APPROVAL` → `DECIDED` / back to `IN_REVIEW` |

## 4. How the decision is made (summary of Part II)

1. **Data quality (Layer 0)** — is the application complete and consistent? Fixable problems → HOLD.
2. **Hard stops (Layer 1)** — age, residency, arrears, BIG/KRD, bankruptcy, sanctions, income eligibility, cooling-off. Any hit → reject.
3. **Fraud and velocity (Layer 2)** — tampered documents, income mismatch, VPN → reject; too many applications → analyst.
4. **Scoring (Layer 3)** — the BIK score gives PD_BIK; the ML model gives PD_ML; both plus application factors give the **internal PD** and the **internal score**. PD above 12.5 % → reject.
5. **Segment (Layer 3)** — the score puts the client into Sigma / Alpha / Beta (high or low). The segment sets the maximum amount and the limits.
6. **Affordability (Layer 3)** — DSTI, DTI, LTI, residual income, exposure. The engine computes the maximum amount; if the request does not fit, it makes a counter-offer.
7. **Routing (Layer 4)** — no trigger → automatic decision; any trigger → analyst, with the authority level the case requires.

## 5. Roles and authority

| User (demo) | Role | Can approve total exposure up to |
|---|---|---|
| `analyst_1` | Risk analyst | analyses all manual cases; recommends approval for any amount; may cut the amount / shorten the term; rejects |
| `approver_1` | Risk approver | gives every approval; may reject or return a recommendation to the analyst; may also claim, analyse and decide a case alone; quality control |

 An analyst's case is always seen by two people (analyst recommends, approver approves); a case the approver analyses is decided by the approver alone. The system blocks approval when documents are not verified.

## 6. Glossary

| Term | Meaning |
|---|---|
| **PD** | Probability of default — chance the client stops repaying within the observation period |
| **PD_BIK** | PD derived from the BIK credit-bureau score |
| **PD_ML** | PD from the bank's machine-learning model |
| **Internal PD / score** | Combined PD of BIK, ML and application factors; the score is the same number on a points scale (600 = 2 %, +40 points = odds doubled) |
| **Segment** | Risk class (Sigma, Alpha, Beta; each high / low) that sets the maximum amount and limits |
| **STP** | Straight-through processing — decided by the engine without a human |
| **DSTI** | Debt service to income — all monthly instalments / monthly income |
| **DTI** | Debt to income — all unsecured debt / annual income |
| **LTI** | Loan to income — new loan / annual income |
| **Residual income** | Income left after living costs and all instalments |
| **Exposure** | Total unsecured debt of the client after the new loan |
| **Trigger code** | Named reason a case needs a human (TR_xxx, DQ_003, RF_001…) |
| **Exception** | Catalogued, limited deviation an analyst may approve with justification (EX_xx) |
| **DoA** | Delegation of authority — who may approve how much |
| **Bypass** | Whitelist flag: rules that would reject the client send the case to manual review, decided by the approver |
| **Blacklist** | Permanent block of a client |
| **Cooling-off** | Period after a decision during which a new application is rejected |
| **AIS / PSD2** | Automatic download of bank-account history used to verify income |
