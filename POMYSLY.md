# POMYSLY (not built)

- Real authentication (sessions / tokens) for all staff endpoints; today only `/decisions/{id}/liabilities` checks the staff role.
- Engine rules reading the 5-year payment history (e.g. serious delays → manual review) instead of only a score adjustment.
- Client endpoint `/client/liabilities` identifies the client by PESEL + ID card number only (as the rest of the demo portal). A real bank would use an authenticated session (bank login / mObywatel) so nobody can list someone else's debts knowing their PESEL; also rate limiting.
- Show in the case how the new consolidation instalment compares with the instalments it replaces (saving per month) as a KPI tile.
- Dashboard: consolidation share and average monthly saving.
- Queue: icon / filter for consolidation cases.
- Analyst could untick a debt (change the consolidation choice) with engine re-evaluation, like Adjust terms.
- Export of the BIK-style history to PDF for the case file.
- Product amount/term outside the product range is only rejected (PR_001) after the client uploaded documents. The UI sliders prevent it, but the API could answer 422 at pre-check instead (all products, not consolidation-specific).
