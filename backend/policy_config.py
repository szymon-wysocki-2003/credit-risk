"""All credit policy parameters (single source of truth, mirrored in docs/POLICY.md)."""

POLICY_VERSION = "retail-1.0"

# ---- Layer 0 ----
REQUIRED_CONSENTS = ["GDPR", "AML", "KYC", "BIK", "BIG", "KRD", "CRIF", "TRUTHFULNESS"]
SMALL_AMOUNT_MAX = 10_000          # DQ_005 vs DQ_005b boundary
INCOME_WINDOW_MONTHS = 6
INCOME_WINDOW_CUTOFF_DAY = 9
BIK_TTL_DAYS = {"CONSENT": 7, "AFTER_REJECTION": 30}

# ---- Layer 1 ----
MIN_AGE = 18
MAX_AGE_AT_MATURITY = 75
OLDER_AGE_TRIGGER = 70             # TR_007
ARREARS_7D_MAX = 50
ARREARS_30D_MAX = 100
BIG_KRD_MAX = 200
BIG_KRD_RECENT_DAYS = 30
ELIGIBLE_RESIDENCY = {"PL", "EU", "PERMIT"}

INCOME_SOURCES = {
    # code: (label, account_only, min_tenure_months, reduced_tenure_allowed)
    "UOP": ("Employment contract (UoP)", False, 6, True),
    "MANDATE": ("Mandate contract (umowa zlecenie)", True, 6, True),
    "JDG": ("Sole trader / B2B (JDG)", True, 12, False),
    "COMPANY": ("Company owner / partner", True, 6, True),
    "RENTAL": ("Rental income", True, 6, True),
    "ALIMONY": ("Alimony", True, 6, True),
    "BENEFIT_800": ("800+ child benefit", True, 6, True),
    "FOREIGN": ("Foreign income", True, 6, True),
    "PENSION": ("Pension / disability pension", True, 0, False),
}
REDUCED_TENURE_MIN = 3

COOLING_OFF_DAYS = {"CP_001": 1, "CP_002": 30, "CP_003": 45, "CP_004": 30}

# ---- Layer 2 ----
INCOME_MISMATCH_FRAUD = 0.20       # declared > verified by more than 20 %
VELOCITY_MAX_APPS_30D = 3
VELOCITY_MAX_APPROVALS = 1

# ---- Layer 3 ----
GRADES = ["A", "B", "C", "D", "E", "F"]
PD_GRADE_UPPER = [("A", 0.025), ("B", 0.040), ("C", 0.055), ("D", 0.070), ("E", 0.100)]  # else F
BIK_GRADE_LOWER = [("A", 80), ("B", 70), ("C", 60), ("D", 50), ("E", 40)]                # else F
THIN_FILE_GRADE = "C"
THIN_FILE_TRIGGER_AMOUNT = 5_000

GRADE_CAPS = {  # absolute cap, income multiple
    "A": (200_000, 15),
    "B": (150_000, 12),
    "C": (80_000, 9),
    "D": (40_000, 6),
    "E": (10_000, 3),
}
BANK_MAX_EXPOSURE = 200_000

DSTI_BANDS = [(3_000, 0.40), (6_000, 0.50), (float("inf"), 0.60)]  # (income upper bound, max DSTI)
REVOLVING_INSTALMENT_RATE = 0.03
LIVING_COST = {"applicant": 1_300, "adult": 900, "child": 700}
DISPOSABLE_BUFFER = 300

PRODUCTS = {
    # code: label, min, max, term_min, term_max, apr (None = revolving 3 %), allowed grades
    "CASH_LOAN": ("Cash loan", 1_000, 150_000, 6, 120, 0.149, "ABCDE"),
    "CONSOLIDATION": ("Consolidation loan", 5_000, 200_000, 12, 120, 0.129, "ABCDE"),
    "OVERDRAFT": ("Overdraft", 500, 30_000, 12, 12, None, "ABCDE"),
    "CREDIT_CARD": ("Credit card", 500, 50_000, 12, 12, None, "ABCDE"),
    "INSTALMENT_0": ("0% instalment loan", 300, 30_000, 3, 36, 0.0, "ABCDE"),
    "BNPL": ("Buy now, pay later", 50, 3_000, 1, 3, 0.0, "ABC"),
}

STP_MAX_AMOUNT = 50_000            # TR_002
GRADE_C_STP_MAX = 20_000           # TR_003

# ---- Layer 4 ----
EXCEPTIONS = {
    "EX_01": ("Shorter tenure (3-5 months) with additional documents", 1),
    "EX_02": ("Risk grade E, amount <= 10,000 PLN", 2),
    "EX_03": ("DSTI above limit by up to 5 pp", 2),
    "EX_04": ("Exposure above grade cap by up to 20 %", 3),
    "EX_05": ("Living-cost buffer reduced (down to 0 PLN)", 2),
    "EX_06": ("More than 2 exceptions on one case", 4),
}
DSTI_EXCEPTION_PP = 0.05
EXPOSURE_EXCEPTION_PCT = 0.20
GRADE_E_EXCEPTION_MAX = 10_000

AUTHORITY_LEVELS = {1: ("Analyst", 50_000), 2: ("Senior analyst", 100_000),
                    3: ("Credit manager", 200_000), 4: ("Credit committee / CRO", float("inf"))}
USERS = {"analyst_1": 1, "senior_1": 2, "manager_1": 3, "committee_1": 4}

TRIGGERS = {
    "RF_001": "Politically exposed person (PEP)",
    "DQ_003": "Applicant geolocated outside Poland",
    "DQ_005b": "External database error on a larger amount",
    "VEL_001": "Application velocity",
    "TR_001": "Tenure 3-5 months - additional documents required",
    "TR_002": "Amount above STP threshold",
    "TR_003": "Risk grade requires manual underwriting",
    "TR_004": "Thin BIK file on a larger amount",
    "TR_005": "DSTI within exception band",
    "TR_006": "Cash-paid employment income",
    "TR_007": "Final instalment at age 70-75",
    "TR_008": "Whitelisted client (BYPASS) - policy would reject",
    "TR_009": "Exposure within exception band above grade cap",
    "TR_010": "Living-cost buffer within exception band",
}

REASON_MESSAGES = {
    "RJ_BIK": "We cannot grant the credit based on information from the Credit Information Bureau (BIK). You can obtain your BIK report free of charge.",
    "RJ_BIG": "We cannot grant the credit based on information from an economic information bureau (BIG/KRD). You may request the data from the bureau.",
    "RJ_AFF": "Your current income and obligations do not allow us to grant the requested credit safely.",
    "RJ_RISK": "Your application does not meet our credit risk criteria.",
    "RJ_ELIG": "Your application does not meet the eligibility criteria (age, residency, income source or employment period).",
    "RJ_COOL": "A new application can be submitted after {date}.",
    "RJ_GEN": "We are unable to grant the credit.",
    "RJ_TECH": "A technical error occurred and we are already working on it. Please submit a new application tomorrow.",
}
REASON_BY_CODE = {
    "HS_003": "RJ_BIK", "HS_004": "RJ_BIK", "HS_005": "RJ_BIK", "HS_006": "RJ_BIK",
    "HS_007": "RJ_BIG", "RS_003": "RJ_AFF", "RS_001": "RJ_RISK", "RS_002": "RJ_RISK", "RS_004": "RJ_RISK",
    "HS_001": "RJ_ELIG", "HS_002": "RJ_ELIG", "HS_009": "RJ_ELIG", "HS_010": "RJ_ELIG", "PR_001": "RJ_ELIG",
    "CP_001": "RJ_COOL", "CP_002": "RJ_COOL", "CP_003": "RJ_COOL", "CP_004": "RJ_COOL",
    "HS_008": "RJ_GEN", "FR_001": "RJ_GEN", "FR_002": "RJ_GEN", "FR_003": "RJ_GEN", "CP_005": "RJ_GEN",
    "DQ_005": "RJ_TECH",
}
AUTOMATED_DECISION_NOTE = ("This decision was made automatically. You have the right to obtain human intervention, "
                           "to express your point of view and to contest the decision - reply in the application chat.")
