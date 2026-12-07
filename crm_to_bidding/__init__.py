"""Turn closed-won CRM revenue into conversion values an ad platform can bid on."""

STAGES = ("lead", "mql", "demo", "opportunity", "won")
VALUE_STAGES = STAGES[:-1]
TIER_OF_BAND = {"20-49": "small", "50-199": "mid", "200-500": "large"}
