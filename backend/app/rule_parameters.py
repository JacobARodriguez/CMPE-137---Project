"""Shared parameter validation for API input and legacy stored profiles."""

import math

from app.domain import RuleType

RULE_DEFAULTS: dict[RuleType, dict] = {
    RuleType.ORB: {"minutes": 15, "threshold_pct": 0.1},
    RuleType.EMA_CROSS: {"fast": 9, "slow": 21},
    RuleType.VOLUME_SPIKE: {"lookback": 20, "multiple": 2.0},
    RuleType.VWAP_RECLAIM: {"lookback": 30},
}


# Raises ValueError if a rule's parameters are invalid: unknown names,
# non-positive numbers, fractional periods, or fast EMA >= slow EMA.
def validate_parameters(rule_type: RuleType, params: dict) -> None:
    defaults = RULE_DEFAULTS.get(rule_type)
    if defaults is None or not isinstance(params, dict):
        raise ValueError("Unsupported rule or parameter object")
    if params.keys() - defaults.keys():
        raise ValueError(f"Unsupported parameters for {rule_type.value}")
    values = defaults | params
    for key, value in values.items():
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            # Pydantic converts ValueError (not TypeError) into a client 422.
            raise ValueError(f"{key} must be a positive number")  # noqa: TRY004
        try:
            valid = math.isfinite(value) and value > 0
        except OverflowError:
            valid = False
        if not valid:
            raise ValueError(f"{key} must be a finite positive number")
        if isinstance(defaults[key], int) and not isinstance(value, int):
            raise ValueError(f"{key} must be a positive integer")  # noqa: TRY004
    if rule_type == RuleType.EMA_CROSS and values["fast"] >= values["slow"]:
        raise ValueError("Fast EMA period must be lower than slow EMA period")
