"""Sandbox business-registry check (CEIDG / KRS / REGON / VAT white list) for the declared employer or the
applicant's own business. Nothing is queried for real: the status is derived deterministically from the NIP,
and sandbox scenarios can force a status."""
import random
from datetime import date, timedelta
from typing import Any, Dict, Optional

NIP_WEIGHTS = (6, 5, 7, 2, 3, 4, 5, 6, 7)
REGON_WEIGHTS = (8, 9, 2, 3, 4, 5, 6, 7)
STATUSES = ("ACTIVE", "SUSPENDED", "CLOSED", "NOT_FOUND", "UNAVAILABLE")
STATUS_LABELS = {"ACTIVE": "Active", "SUSPENDED": "Suspended (business activity suspended)",
                 "CLOSED": "Closed / deleted from the register", "NOT_FOUND": "Not found in any register",
                 "UNAVAILABLE": "Register unavailable"}


def normalize_nip(nip: Optional[str]) -> str:
    return "".join(ch for ch in str(nip or "") if ch.isdigit())


def valid_nip(nip: Optional[str]) -> bool:
    n = normalize_nip(nip)
    if len(n) != 10 or n == "0" * 10:
        return False
    check = sum(int(n[i]) * NIP_WEIGHTS[i] for i in range(9)) % 11
    return check != 10 and check == int(n[9])


def generate_nip(rng: random.Random) -> str:
    while True:
        head = [rng.randint(1, 9)] + [rng.randint(0, 9) for _ in range(8)]
        check = sum(d * w for d, w in zip(head, NIP_WEIGHTS)) % 11
        if check != 10:
            return "".join(map(str, head)) + str(check)


def _regon(rng: random.Random) -> str:
    head = [rng.randint(0, 9) for _ in range(8)]
    return "".join(map(str, head)) + str(sum(d * w for d, w in zip(head, REGON_WEIGHTS)) % 11 % 10)


def lookup(nip: str, name: Optional[str] = None, own_business: bool = False,
           forced_status: Optional[str] = None, today: Optional[date] = None) -> Dict[str, Any]:
    """Simulated registry answer. Default: ACTIVE (sandbox clients are mostly regular)."""
    n = normalize_nip(nip)
    rng = random.Random("registry-" + n)
    status = forced_status or "ACTIVE"
    on = today or date.today()
    return {
        "nip": n, "regon": _regon(rng) if status not in ("NOT_FOUND", "UNAVAILABLE") else None,
        "name": (name or "").strip() or None,
        "register": "CEIDG" if own_business else rng.choice(["KRS", "KRS", "CEIDG", "REGON"]),
        "status": status, "status_label": STATUS_LABELS[status],
        "registered_since": (on - timedelta(days=rng.randint(400, 6000))).isoformat()
        if status not in ("NOT_FOUND", "UNAVAILABLE") else None,
        "checked_on": on.isoformat(), "sandbox": True,
    }
