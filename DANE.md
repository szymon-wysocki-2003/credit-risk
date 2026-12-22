# DANE — fictional liabilities (TEST DATA ONLY)

Nothing is queried from BIK or any bank. `backend/liabilities.py` generates every client's liabilities from the PESEL
(`random.Random("liabilities-" + PESEL)`), so the same client always gets the same data — after a refresh, in the client
portal, in the analyst case view and in the policy engine. Every API response carries `"test_data": true`.

**Reference date** = first day of the current month (data is stable within a month). History window = 60 months.
The case view shows the data **as of the month of the application** (stored in the dossier), so it matches what the engine assessed. Applications made before the generator existed, or whose stored balances differ from the regenerated list (after generator fixes), are marked as older data.

## How many and which
- Number of facilities (open or closed in the last 5 years): 0–5, weights 15/25/25/18/11/6 % → ~15 % of clients have none.
- Type weights: cash loan 40, credit card 24, car loan 14, overdraft 14, mortgage 8 (max one mortgage).

| Type | Amount (step) | Term | APR |
|---|---|---|---|
| Cash loan | 5,000–60,000 (1,000) | 24–96 m (12) | 9.5–14.4 % |
| Car loan | 20,000–120,000 (5,000) | 36–84 m (12) | 8–12 % |
| Mortgage | 150,000–600,000 (10,000) | 240–360 m (60), shorter to end by age 75 | 6.5–8.5 % |
| Credit card | limit 2,000–20,000 | renewable | 14.4 % |
| Overdraft | limit 1,000–10,000 (500) | renewable | 12–14.4 % |

All rates stay within the statutory maximum (14.5 %, Policy Appendix E).

## Instalment loans
- A mortgage is held only by clients aged ~23.5–70, opened from age 23 and repaid by age 75 (term shortened, at least 60 months).
- No credit is opened before the client's 18th birthday (from the PESEL; clients adult for under 6 months have none; tested).
- Opened 2 … min(term + 30, 120) months ago → some are already repaid (shown as CLOSED if closed in the last 5 years).
- Instalment = annuity: `P·r / (1 − (1+r)^−n)`, `r = APR/12`.
- Month by month: `balance = balance·(1+r) − paid`; last instalment pays the rest. The current balance is the balance after
  the last month of the history (tested).
- A missed instalment (`MISSED`, 30/60/90 days past due) is added to the next payment (catch-up); interest keeps running,
  so the balance stays consistent with what was actually paid.

## Cards and overdrafts
- Usage 0/10/30/50/80 % of the limit (±10 % per month); minimum payment `max(5 % of balance, min(balance, 50 PLN))`, paid.
- Burden in affordability = 5 % of the limit (same as the policy; shown to staff). The client sees their real minimum repayment of the last month. 20 % of them were closed in the last 5 years.

## Delays (payment profile)
- Drawn: 72 % clean, 20 % minor, 8 % serious; measured on 20,000 clients after old facilities drop out of the 5-year window (78.5 / 17.6 / 3.9 %):
  ~78 % clean, ~18 % minor (1–2 late payments, 5–26 days), ~4 % serious (1–3 consecutive missed instalments on one loan,
  30–90 days, then caught up). All episodes are in the past and cured.
- BIK score in the engine: −8 for minor, −25 for serious history (score itself is generated separately, 470–560).
- Engine decision on the history (policy HS_014 / TR_018 / TR_019), measured on 3,000 clients: 90+ days in 24 months or 30+
  days in 12 months -> automatic rejection (~2 %); older 30+ days -> analyst, TR_018 (~2 %); any shorter delay -> analyst,
  TR_019 (~18 %); clean -> no flag (~78 %).

## Who sees what
- **Client** `POST /client/liabilities` (PESEL + ID card + `bik_consent: true`, otherwise 403 — nothing is queried before the client authorizes the BIK check): open debts only — type, remaining amount, instalment, remaining /
  total term, whether it can be consolidated. Strict response model: no history, no delays, no lender, no score.
- **Staff** `GET /decisions/{id}/liabilities` with header `X-User` = `analyst_1` / `approver_1` (403 otherwise): all items,
  monthly history, delays, consolidation marks.

## Consolidation
- Mortgage cannot be consolidated (secured on property); a card / limit with nothing used has nothing to repay; any other open debt can. Nothing is ticked at first.
- Chosen loans are repaid from the new loan (their instalment leaves DSTI, balance leaves exposure); a chosen card / overdraft
  is repaid and closed (its limit no longer counts).
- Mortgage balance never counts in unsecured exposure (its instalment does count in DSTI).
- Bank maximum: 250,000 PLN per loan and 300,000 PLN total unsecured debt (bureau loans without mortgages, card / overdraft
  limits, plus loans this bank already granted). A client already at 300,000 who does not consolidate is rejected at once (HS_013).
  On a consolidation the client must tick enough debts that the debts kept + the new loan stay within 300,000; the extra cash
  the client asks for is offered only within that room (none if the debts already fill it). The engine checks the same (AF_005).
- Extra cash: the client types it on the consolidation screen; loan amount = chosen debts (full PLN) + extra cash.
- Sandbox scenarios that define their own bureau loans (e.g. `CONSOLIDATION`) override the generated data in the engine. Scenarios that only clear the loans (e.g. `AFFORDABILITY_TIGHT`) keep the debts a consolidation repays.

## Sample applications (queue button / `POST /admin/sample-data`)
- Risk of an ordinary applicant (portal without a scenario): model band drawn from `ABBBCCDDDEE`
  (A < 2.5 %, B 2.5-4 %, C 4-5.5 %, D 5.5-7 %, E 7-10 % PD).
- A batch from the queue button (30) is two thirds sandbox scenarios and one third ordinary applicants; a large batch
  covers every scenario once and fills the rest mostly with ordinary applicants. Measured on 12 button batches: 37 % of
  the cases in the queue have PD above 5 %, 12 % above 7 % (before: 15 % / 6 %).
- Income of a sample client is at least `current debt service / 0.35` (people got their loans because they could pay them).
- Declared instalments / limits = the generated ones (the client declares what they really pay).
- ~35 % of sample cash loans whose client has consolidable debts become consolidations: 1..n debts chosen, amount =
  their balance rounded up to 1,000 (+0/2,000/5,000 extra cash), term 48/60/84 months.
- Sandbox scenarios with their own bureau loans keep those (the case card says so).

## Demo identities (fictional, valid checksums)
The portal does not let you type personal data (the sample button fills it; on a consolidation it draws a client with debts).
Use these with the API, e.g. `POST /client/liabilities {"pesel": ..., "id_number": ..., "bik_consent": true}`; in the portal the
no-debt screens appear when the sample is drawn on another product and you then switch to Consolidation.
Balances are as of 2026-12 and move month by month.

| Case | PESEL | ID card | Open debts |
|---|---|---|---|
| 2+ consolidable debts, clean history | 82022496090 | OHA791141 | overdraft 223 PLN, cash loan 18,996 PLN |
| consolidable debt + serious past delays (staff sees them, client does not) | 82101155777 | CRR044729 | cash loan 9,229 PLN |
| mortgage only (nothing to consolidate → "switch to a cash loan") | 87092283856 | UDH399869 | mortgage 349,356 PLN |
| no loans at all | 92012404051 | WLL576169 | — |
