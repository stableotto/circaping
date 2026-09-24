"""v0 targets on the test split (SPEC section 8)."""

from contracts.models import FactField

KEY_FIELDS = frozenset({
    FactField.POLICY_NUMBER, FactField.CARRIER_NAME, FactField.EFFECTIVE_DATE, FactField.EXPIRATION_DATE,
    FactField.CANCELLATION_EFFECTIVE_DATE, FactField.DWELLING_COVERAGE_CENTS, FactField.LOSS_SETTLEMENT_DWELLING,
    FactField.DEDUCTIBLE_ALL_PERILS_CENTS, FactField.DEDUCTIBLES_OTHER, FactField.MORTGAGEE_NAME,
    FactField.MORTGAGEE_LOAN_NUMBER, FactField.PERILS_COVERED, FactField.PERILS_EXCLUDED,
    FactField.FLOOD_BUILDING_COVERAGE_CENTS,
})

KEY_FIELD_ACCURACY = 0.98
RULE_STATUS_ACCURACY = 0.99
MAX_ECE = 0.03
MAX_UNSAFE_AUTO_CLEARS = 0  # any nonzero value fails the run, always
