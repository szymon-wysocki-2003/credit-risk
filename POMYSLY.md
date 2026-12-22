# POMYSLY (not built)

- Real authentication (sessions / tokens) for all staff endpoints; today only `/decisions/{id}/liabilities` checks the staff role.
- Engine rules reading the 5-year payment history (e.g. serious delays → manual review) instead of only a score adjustment.
