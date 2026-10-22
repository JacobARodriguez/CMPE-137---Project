"""8-K item codes.

The item code is the signal. A filing tagged 2.02 is an earnings release and
5.02 is an executive departure, which is enough to build a headline and score
materiality -- so we never fetch and parse the 8-K document body, saving an SEC
request per filing for very little lost information.
"""

from __future__ import annotations

ITEM_DESCRIPTIONS: dict[str, str] = {
    "1.01": "Entry into a Material Definitive Agreement",
    "1.02": "Termination of a Material Definitive Agreement",
    "1.03": "Bankruptcy or Receivership",
    "1.05": "Material Cybersecurity Incidents",
    "2.01": "Completion of Acquisition or Disposition of Assets",
    "2.02": "Results of Operations and Financial Condition",
    "2.03": "Creation of a Direct Financial Obligation",
    "2.04": "Triggering Events That Accelerate a Financial Obligation",
    "2.05": "Costs Associated with Exit or Disposal Activities",
    "2.06": "Material Impairments",
    "3.01": "Notice of Delisting or Failure to Satisfy a Listing Rule",
    "3.02": "Unregistered Sales of Equity Securities",
    "3.03": "Material Modification to Rights of Security Holders",
    "4.01": "Changes in Registrant's Certifying Accountant",
    "4.02": "Non-Reliance on Previously Issued Financial Statements",
    "5.01": "Changes in Control of Registrant",
    "5.02": "Departure or Election of Directors or Principal Officers",
    "5.03": "Amendments to Articles of Incorporation or Bylaws",
    "5.07": "Submission of Matters to a Vote of Security Holders",
    "7.01": "Regulation FD Disclosure",
    "8.01": "Other Events",
    "9.01": "Financial Statements and Exhibits",
}


# How material an item code is, 0..1. These are structured facts, not a guess:
# a 1.03 is a bankruptcy whatever its wording, so running a keyword heuristic
# over the item's title would be indirection that loses information. The text
# scorer still supplies direction, which item codes do not carry.
ITEM_WEIGHTS: dict[str, float] = {
    "1.03": 0.95,  # bankruptcy
    "4.02": 0.85,  # financials can no longer be relied upon
    "2.01": 0.70,  # completed acquisition or disposition
    "2.02": 0.70,  # earnings release
    "1.05": 0.70,  # material cybersecurity incident
    "5.01": 0.70,  # change in control
    "2.06": 0.65,  # material impairment
    "5.02": 0.60,  # executive or director departure
    "1.01": 0.55,  # material definitive agreement
    "1.02": 0.55,
    "2.04": 0.55,
    "3.01": 0.55,  # delisting notice
    "2.03": 0.45,
    "2.05": 0.45,
    "4.01": 0.45,
    "3.02": 0.40,
    "3.03": 0.40,
    "7.01": 0.35,  # Regulation FD disclosure
    "8.01": 0.30,  # other events
    "5.03": 0.25,
    "5.07": 0.20,  # shareholder vote results
    "9.01": 0.15,  # exhibits; almost always attached to a substantive item
}
DEFAULT_ITEM_WEIGHT = 0.30


def weight(items: tuple[str, ...]) -> float:
    """Materiality of the most significant item code in a filing."""
    if not items:
        return DEFAULT_ITEM_WEIGHT
    return max(ITEM_WEIGHTS.get(code, DEFAULT_ITEM_WEIGHT) for code in items)


def describe(items: tuple[str, ...]) -> str:
    """Human-readable summary line for a set of 8-K item codes."""
    if not items:
        return "8-K filing"
    parts = [
        f"{code} {ITEM_DESCRIPTIONS[code]}" if code in ITEM_DESCRIPTIONS else code
        for code in items
    ]
    return "8-K: " + "; ".join(parts)
