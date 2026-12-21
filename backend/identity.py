"""Polish identity helpers: PESEL and ID card number validation + test generators.

Generators produce checksum-valid but synthetic values for the sandbox environment.
"""
import random
import re
from datetime import date, timedelta
from typing import Optional

PESEL_WEIGHTS = (1, 3, 7, 9, 1, 3, 7, 9, 1, 3)
ID_WEIGHTS = (7, 3, 1, 9, 7, 3, 1, 7, 3)
ID_RE = re.compile(r"^[A-Z]{3}\d{6}$")

FIRST_NAMES = ["Anna", "Piotr", "Katarzyna", "Tomasz", "Magdalena", "Michal", "Agnieszka", "Pawel", "Ewa", "Jakub"]
LAST_NAMES = ["Nowak", "Kowalski", "Wisniewski", "Wojcik", "Kaminski", "Lewandowski", "Zielinski", "Szymanski"]


def _pesel_check_digit(first10: str) -> int:
    return (10 - sum(int(d) * w for d, w in zip(first10, PESEL_WEIGHTS)) % 10) % 10


def pesel_birth_date(pesel: str) -> Optional[date]:
    yy, mm, dd = int(pesel[0:2]), int(pesel[2:4]), int(pesel[4:6])
    for offset, century in ((80, 1800), (0, 1900), (20, 2000), (40, 2100), (60, 2200)):
        if offset < mm <= offset + 12:
            try:
                return date(century + yy, mm - offset, dd)
            except ValueError:
                return None
    return None


def validate_pesel(pesel: str) -> bool:
    if not re.fullmatch(r"\d{11}", pesel or ""):
        return False
    if pesel_birth_date(pesel) is None:
        return False
    return _pesel_check_digit(pesel[:10]) == int(pesel[10])


def _id_char_value(ch: str) -> int:
    return ord(ch) - 55 if ch.isalpha() else int(ch)  # A=10 ... Z=35


def validate_id_number(id_number: str) -> bool:
    s = (id_number or "").upper()
    if not ID_RE.fullmatch(s):
        return False
    return sum(_id_char_value(c) * w for c, w in zip(s, ID_WEIGHTS)) % 10 == 0


def normalize_id_number(id_number: str) -> str:
    return re.sub(r"\s+", "", id_number or "").upper()


def generate_pesel(rng: Optional[random.Random] = None, min_age: int = 21, max_age: int = 70) -> str:
    rng = rng or random.Random()
    today = date.today()
    birth = today - timedelta(days=rng.randint(min_age * 365, max_age * 365))
    month = birth.month + (20 if birth.year >= 2000 else 0)
    first10 = f"{birth.year % 100:02d}{month:02d}{birth.day:02d}{rng.randint(0, 9999):04d}"
    return first10 + str(_pesel_check_digit(first10))


def pesel_for_birth_date(birth: date, rng: Optional[random.Random] = None) -> str:
    rng = rng or random.Random()
    month = birth.month + (20 if birth.year >= 2000 else 0)
    first10 = f"{birth.year % 100:02d}{month:02d}{birth.day:02d}{rng.randint(0, 9999):04d}"
    return first10 + str(_pesel_check_digit(first10))


def generate_id_number(rng: Optional[random.Random] = None) -> str:
    rng = rng or random.Random()
    letters = "".join(rng.choice("ABCDEFGHIJKLMNOPQRSTUVWXYZ") for _ in range(3))
    digits = [rng.randint(0, 9) for _ in range(5)]
    s = sum(_id_char_value(c) * w for c, w in zip(letters, ID_WEIGHTS[:3]))
    s += sum(d * w for d, w in zip(digits, ID_WEIGHTS[4:]))
    check = s % 10  # weight 9 on check digit => check = S mod 10
    return f"{letters}{check}{''.join(map(str, digits))}"


def generate_identity(rng: Optional[random.Random] = None) -> dict:
    rng = rng or random.Random()
    return {
        "first_name": rng.choice(FIRST_NAMES),
        "last_name": rng.choice(LAST_NAMES),
        "pesel": generate_pesel(rng),
        "id_number": generate_id_number(rng),
    }
