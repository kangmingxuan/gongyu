"""Closed CLI and ledger vocabularies."""

ATTEMPT_MODES = ("primary", "co-review", "shadow-trial")
TRUST_LEVELS = ("trusted", "untrusted-external")
OUTCOMES = ("pass", "material_failure", "inconclusive")
OUTCOME_ALIAS = "material-failure"
DECISION_ACTIONS = ("promote-primary", "clear-primary", "retire", "retest", "approve-grant", "cooldown", "revoke")
COOLDOWN_SCOPES = ("binding", "agent", "pool")
ACCEPTANCE_MODES = ("worker", "lead")
ACCEPTANCE_RESULTS = ("pass", "fail")
