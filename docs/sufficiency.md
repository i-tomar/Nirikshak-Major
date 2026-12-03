# Evidence sufficiency

The score measures how much data supports interpretation of a lead. It is independent of the priority score and of model confidence. All inputs are nonnegative; missing evidence contributes zero. The five normalized components are:

- `transactions = min(transaction_count / 20, 1)`
- `history = min(history_span_days / 30, 1)`
- `features = observed_numeric_features / expected_numeric_features`
- `network = min(network_observation_count / 5, 1)`
- `groups = independent_evidence_groups_present / 3`

The score is `0.30 transactions + 0.20 history + 0.15 features + 0.15 network + 0.20 groups`. For a wallet with at most one transaction, the result is capped at 0.34. LOW is below 0.35, MEDIUM is from 0.35 to below 0.70, HIGH is at least 0.70. The cap prevents one transaction with several derived signals from looking like rich history. Each component and the cap are monotone: adding evidence cannot lower the score. These settings are validated in `backend/config/sufficiency.json`; values are operational thresholds, not calibrated probabilities.

Independent groups count the nonempty Behavioural, Structural and Network/Contextual ledger groups. A group contributes at most once regardless of how many related items it contains. A network observation inferred from a transaction is still contextual evidence, not direct identity evidence. A LOW score triggers SPARSE_HISTORY in the alert's blind spots.
