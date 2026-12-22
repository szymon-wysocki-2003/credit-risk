"""All credit policy parameters (single source of truth, mirrored in docs/POLICY.md)."""

POLICY_VERSION = "retail-2.4"

# ---- Layer 0 ----
REQUIRED_CONSENTS = ["GDPR", "AML", "KYC", "BIK", "BIG", "KRD", "CRIF", "TRUTHFULNESS"]
SMALL_AMOUNT_MAX = 10_000          # DQ_005 (<=, auto-close) vs DQ_005b (>, manual) boundary
BUREAU_SOURCES = ["BIK", "BIG", "KRD", "CRIF"]   # any failure = bureau unavailable
INCOME_WINDOW_MONTHS = 6
INCOME_WINDOW_CUTOFF_DAY = 9
MARITAL_STATUSES = {
    "SINGLE": "Single",
    "MARRIED_JOINT": "Married, joint property",
    "MARRIED_SEPARATE": "Married, separate property",
    "SEPARATED": "Legally separated",
    "DIVORCED": "Divorced",
    "WIDOWED": "Widow / widower",
}
PSD2_FAILURE_RATE = 0.15   # sandbox: share of PSD2 (AIS) downloads that fail; the client then uploads statements
PSD2_MONTHS = 6            # months of account history downloaded through PSD2
BIK_TTL_DAYS = {"CONSENT": 7, "AFTER_REJECTION": 30}

# ---- Layer 1 ----
MIN_AGE = 18
MAX_AGE_AT_MATURITY = 75
OLDER_AGE_TRIGGER = 70             # TR_007
OLDER_AGE_TRIGGER_AMOUNT = 10_000   # TR_007 only above this amount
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
    "FOREIGN": ("Foreign income", True, 6, True),
    "PENSION": ("Pension / disability pension", True, 0, False),
}
REDUCED_TENURE_MIN = 3            # retired in 2.1: tenure below the minimum is always a rejection
INCOME_HISTORY_MIN_MONTHS = 6     # HS_012: months of verified income on the account (AIS / statements)

# Employer / own business must be active in a public register (CEIDG, KRS, REGON) - sandbox lookup
EMPLOYER_REQUIRED_SOURCES = {"UOP", "MANDATE", "JDG", "COMPANY"}
OWN_BUSINESS_SOURCES = {"JDG", "COMPANY"}

COOLING_OFF_DAYS = {"CP_001": 1, "CP_002": 30, "CP_003": 45, "CP_004": 30}

# ---- Layer 2 ----
INCOME_MISMATCH_FRAUD = 0.20       # declared > verified by more than 20 %
VELOCITY_MAX_APPS_30D = 3

# ---- Layer 2: behavioural analysis of the account (AIS / statements, last 90 days) ----
GAMBLING_SHARE_TRIGGER = 0.05       # share of outflows to gambling operators
GAMBLING_TX_TRIGGER = 5             # or number of gambling transactions
CRYPTO_SHARE_TRIGGER = 0.20         # transfers to crypto exchanges
INVESTMENT_TX_TRIGGER = 10          # frequent brokerage / FX / trading transfers
NEW_CREDIT_TRIGGER = 3              # new loans or credit lines opened (BIK + account)
PAYDAY_TRIGGER = 1                  # payday-loan (chwilówka) disbursements -> analyst
PAYDAY_REJECT = 3                   # excessive payday borrowing -> reject BH_001

# ---- Layer 3: scores ----
# BIK score scale used by the policy: 400 (worst acceptable) .. 560 (best). Below 400 = reject.
BIK_MIN_ACCEPTED = 400
BIK_MAX = 560
BIK_VALID_RANGE = (0, 600)          # outside -> FLT_002 (data error)
# PD from BIK: logistic curve through PD(400) = 12.5 % and PD(560) = 0.5 %
BIK_PD_AT_MIN = 0.125
BIK_PD_AT_MAX = 0.005
PD_MAX_ACCEPTED = 0.125             # internal PD ceiling (hard, no exception)
ML_PD_KNOCKOUT = 0.25               # RS_005: ML model alone above 25 %
SCORE_DISAGREEMENT_LOGIT = 2.0      # TR_003: |logit(PD_BIK) - logit(PD_ML)| above this

# Internal PD: logit(PD_INT) = W_BIK*logit(PD_BIK) + W_ML*logit(PD_ML) + sum(adjustments)
W_BIK, W_ML = 0.7, 0.3
THIN_FILE_PENALTY = 0.30            # no BIK score: W_BIK = 0, W_ML = 1, + penalty
ADJ_INCOME_SOURCE = {"UOP": 0.0, "PENSION": -0.10, "MANDATE": 0.15, "JDG": 0.20, "COMPANY": 0.15,
                     "RENTAL": 0.20, "FOREIGN": 0.35}
ADJ_TENURE_UNDER_12M = 0.25
ADJ_CASH_SALARY = 0.30
ADJ_AGE_UNDER_25 = 0.20
ADJ_AGE_60_PLUS = 0.10
ADJ_GOOD_CLIENT = -0.20             # earlier approval, no rejection
ADJ_DSTI_BEFORE_OVER_30 = 0.20      # existing debt service > 30 % of income

# Internal score: IS = SCORE_ANCHOR - PDO/ln2 * (logit(PD_INT) - logit(PD_ANCHOR)), clamped
SCORE_ANCHOR, PD_ANCHOR, PDO = 600, 0.02, 40
SCORE_RANGE = (300, 900)

# ---- Layer 3: segments (two tiers each; maximum loan amount per tier) ----
SEGMENTS = [
    # code, family, min internal score, max amount, max total unsecured exposure, LTI, DTI, DSTI cap, STP max
    ("SIGMA_HIGH", "SIGMA", 650, 250_000, 300_000, 1.5, 2.0, 0.60, 120_000),
    ("SIGMA_LOW", "SIGMA", 625, 200_000, 250_000, 1.4, 1.8, 0.60, 100_000),
    ("ALPHA_HIGH", "ALPHA", 600, 150_000, 180_000, 1.2, 1.5, 0.50, 70_000),
    ("ALPHA_LOW", "ALPHA", 570, 100_000, 120_000, 1.0, 1.3, 0.50, 50_000),
    ("BETA_HIGH", "BETA", 530, 50_000, 60_000, 0.8, 1.0, 0.40, 25_000),
    ("BETA_LOW", "BETA", 0, 25_000, 30_000, 0.5, 0.8, 0.40, 10_000),   # floor = PD ceiling 12.5 %
]
SEGMENT_LABELS = {"SIGMA_HIGH": "Sigma high", "SIGMA_LOW": "Sigma low", "ALPHA_HIGH": "Alpha high",
                  "ALPHA_LOW": "Alpha low", "BETA_HIGH": "Beta high", "BETA_LOW": "Beta low"}
THIN_FILE_MAX_SEGMENT = "ALPHA_LOW"   # no BIK history: best possible segment
THIN_FILE_TRIGGER_AMOUNT = 5_000
BANK_MAX_EXPOSURE = 300_000

# ---- Layer 3: affordability ----
INCOME_HAIRCUT = {"UOP": 1.0, "PENSION": 1.0, "MANDATE": 0.9, "JDG": 0.8, "COMPANY": 0.8,
                  "RENTAL": 0.7, "FOREIGN": 0.8}
# Alimony and 800+ child benefit are supplementary, not an income source: not entered, not counted (HS_009 if given).
DSTI_BANDS = [(3_000, 0.40), (6_000, 0.50), (float("inf"), 0.60)]  # (income upper bound, max DSTI)
REVOLVING_INSTALMENT_RATE = 0.05   # monthly burden of a card / overdraft limit
# Living cost: the client must declare monthly household costs; the bank uses
# LC = max(declared costs, 1,500 + 1,100 first child + 300 each next child) + declared rent (rented home).
LIVING_COST = {"household": 1_500, "first_child": 1_100, "next_child": 300}
HOUSING_TYPES = {"OWN": "Own home", "FAMILY": "Living with family", "RENT": "Rented"}
DISPOSABLE_BUFFER = 300
BUFFER_PER_CHILD = 100

# Legal interest cap (Civil Code art. 359 par. 2^1): max interest = 2 x (NBP reference rate + 3.5 pp)
NBP_REFERENCE_RATE = 0.0375          # unchanged since 5 Mar 2026 (RPP decision 2 Dec 2026)
MAX_NOMINAL_RATE = 2 * (NBP_REFERENCE_RATE + 0.035)    # 14.5 %
REVOLVING_NOMINAL_RATE = 0.144       # cards / overdrafts (instalment for affordability = 5 % of limit)
NON_INTEREST_COSTS = 0.0             # no fees or commissions in the demo products (statutory cap not reached)

PRODUCTS = {
    # code: label, min, max, term_min, term_max, apr (None = revolving 5 %), allowed segment families
    "CASH_LOAN": ("Cash loan", 1_000, 250_000, 6, 120, 0.144, ("SIGMA", "ALPHA", "BETA")),
    "CONSOLIDATION": ("Consolidation loan", 5_000, 250_000, 12, 120, 0.129, ("SIGMA", "ALPHA", "BETA")),
    "OVERDRAFT": ("Overdraft", 500, 30_000, 12, 12, None, ("SIGMA", "ALPHA", "BETA")),
    "CREDIT_CARD": ("Credit card", 500, 50_000, 12, 12, None, ("SIGMA", "ALPHA", "BETA")),
    "INSTALMENT_0": ("0% instalment loan", 300, 30_000, 3, 36, 0.0, ("SIGMA", "ALPHA", "BETA")),
    "BNPL": ("Buy now, pay later", 50, 3_000, 1, 3, 0.0, ("SIGMA", "ALPHA")),
}
# Simplified assessment for revolving and purchase-financing products (KNF Rec. T allows simpler rules
# for instalment loans): monthly burden instead of an annuity, LTI not applied. DSTI, DTI, residual income
# and exposure always apply - no exceptions.
PRODUCT_ASSESSMENT = {"CASH_LOAN": "LOAN", "CONSOLIDATION": "LOAN", "CREDIT_CARD": "REVOLVING",
                      "OVERDRAFT": "REVOLVING", "BNPL": "REVOLVING", "INSTALMENT_0": "INSTALMENT"}
LTI_APPLIES = {"LOAN"}
SMALL_TICKET_MAX = 5_000           # BETA_LOW STP limit is the small-ticket limit

# ---- Layer 4 ----
# Exceptions are documentary / verification only. Affordability (payment capacity, DSTI, DTI, LTI,
# residual income, exposure, segment maximum) is NEVER exceeded - there is no exception for it.
EXCEPTIONS = {
    "EX_01": ("Cash salary: ZUS certificate + employer certificate accepted instead of account history", 1),
    "EX_02": ("Employer / business not confirmed in the register: registry extract or employer certificate accepted", 2),
    "EX_03": ("Behavioural risk on the account accepted after statement review", 2),
    "EX_04": ("More than 2 exceptions on one case", 2),
}

# Two roles (retail-2.4): the risk analyst analyses and recommends (any amount); the risk approver gives every approval
AUTHORITY_LEVELS = {1: ("Risk analyst", 50_000), 2: ("Risk approver", float("inf"))}
USERS = {"analyst_1": 1, "approver_1": 2}
ANALYST, APPROVER = 1, 2

SERIOUS_DPD = 30   # days past due in the 5-year history that send a case to an analyst
DPD_REJECT_12M, DPD_REJECT_24M = 30, 90   # recent serious delay: automatic rejection (HS_014)
TRIGGERS = {
    "RF_001": "Politically exposed person (PEP)",
    "DQ_003": "Applicant geolocated outside Poland",
    "DQ_005b": "External database error on a larger amount",
    "VEL_001": "Application velocity",
    "TR_002": "Amount above the segment's STP limit",
    "TR_003": "BIK and ML model scores disagree strongly",
    "TR_004": "Thin BIK file on a larger amount",
    "TR_006": "Cash-paid employment income",
    "TR_007": "Final instalment at age 70-75",
    "TR_008": "Whitelisted client (BYPASS) - policy would reject",
    "TR_013": "More than 2 exceptions - approver",
    "TR_014": "Behavioural risk on the account (gambling / crypto / frequent investments)",
    "TR_015": "Frequent new credit in the last 90 days",
    "TR_016": "Payday loans in the last 90 days",
    "TR_017": "Employer / own business not confirmed in the register",
    "TR_018": "Serious past delay (30+ days) in the 5-year credit history",
    "TR_019": "Past delay (under 30 days) in the 5-year credit history",
    "FLT_001": "ML model score unavailable - BIK-only PD used",
    "FLT_002": "BIK score outside the valid scale - manual bureau check",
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
    "HS_007": "RJ_BIG", "RS_003": "RJ_AFF", "RS_001": "RJ_RISK", "RS_002": "RJ_BIK", "RS_004": "RJ_RISK",
    "HS_001": "RJ_ELIG", "HS_002": "RJ_ELIG", "HS_011": "RJ_ELIG", "HS_012": "RJ_ELIG", "BH_001": "RJ_RISK", "HS_009": "RJ_ELIG", "HS_013": "RJ_AFF", "HS_014": "RJ_BIK", "HS_010": "RJ_ELIG", "PR_001": "RJ_ELIG",
    "CP_001": "RJ_COOL", "CP_002": "RJ_COOL", "CP_003": "RJ_COOL", "CP_004": "RJ_COOL",
    "RS_005": "RJ_RISK", "RS_006": "RJ_AFF", "HS_008": "RJ_GEN", "FR_001": "RJ_GEN", "FR_002": "RJ_GEN", "FR_003": "RJ_GEN", "CP_005": "RJ_GEN",
    "DQ_005": "RJ_TECH",
}
AUTOMATED_DECISION_NOTE = ("This decision was made automatically. You have the right to obtain human intervention, "
                           "to express your point of view and to contest the decision - reply in the application chat. "
                           "You may also request, free of charge, a written explanation of the creditworthiness assessment "
                           "and of the factors, including personal data, that influenced it.")
# Analyst path (retail-2.2)
FOUR_EYES_AMOUNT = 50_000            # analyst approval at / above this amount, or with exceptions -> approver
ANALYST_REJECT_REASONS = ["RJ_AFF", "RJ_BIK", "RJ_BIG", "RJ_RISK", "RJ_ELIG", "RJ_GEN"]   # basic reasons only
HUMAN_DECISION_NOTE = ("This decision was made by a credit analyst. You may reply in the application chat "
                       "to request an explanation of the creditworthiness assessment.")
QC_SAMPLE_RATE_DEFAULT = 0.05        # share of automatic (engine) decisions sampled for quality control
QC_RATE_MIN_AUTHORITY = 2            # approver sets the QC sampling rate
PEP_MIN_AUTHORITY = 2                # AML Act: senior-management approval of a PEP relationship -> approver
