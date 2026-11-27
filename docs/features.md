# Wallet feature definitions (Phase 3A)

All values derive from normalized transactions, observations, correlations, detector evidence or inferred common-input clusters. No feature reads `ground_truth.json`, labels, or generator scenario names. UTC is used for time features. Missing or non-finite numeric values become zero; absence is not evidence of innocence. The original 24 model inputs remain in `NUMERICAL_FEATURE_NAMES`; 18 additional columns are published for analysis without changing the Phase 0 model contract.

| Feature | Definition; indication; leak-free basis |
| --- | --- |
| transaction_count | Distinct wallet transactions; activity; observed TXIDs only. |
| input_transaction_count | Distinct transactions spending from wallet; spending activity; observed inputs only. |
| output_transaction_count | Distinct transactions paying wallet; receiving activity; observed outputs only. |
| total_input_amount | Sum of wallet input BTC; spent volume; observed amounts only. |
| total_output_amount | Sum of wallet output BTC; received volume; observed amounts only. |
| average_transaction_amount | Mean per-transaction wallet amount; typical size; observed amounts only. |
| transaction_amount_stddev | Population standard deviation of per-transaction amount; variability; observed amounts only. |
| wallet_degree | Distinct transaction counterparties; graph connectivity; observed input/output addresses only. |
| unique_counterparty_count | Distinct input/output counterparties; interaction breadth; observed addresses only. |
| input_output_ratio | `(input volume+1e-8)/(output volume+1e-8)`; flow imbalance; observed amounts only. |
| activity_duration_seconds | Last minus first observed transaction time; history span; observed UTC time only. |
| mean_time_gap_seconds | Mean ordered intertransaction gap; cadence; observed UTC time only. |
| burstiness | `(gap standard deviation-gap mean)/(gap standard deviation+gap mean)`; irregular timing; observed UTC time only. |
| amount_fragmentation_score | Mean `1-1/output_count`; output splitting; observed output list only. |
| unique_ip_count | Distinct observed source and destination IPs; network breadth; observed metadata only. |
| unique_asn_count | Distinct observed ASNs; network breadth; observed metadata only. |
| unique_country_count | Distinct observed countries; geographic breadth; observed metadata only. |
| network_observation_count | Number of wallet transaction observations; context coverage; observed metadata only. |
| mean_fee | Mean fee across wallet transactions; fee behavior; observed fee only. |
| max_fee | Maximum fee across wallet transactions; fee extreme; observed fee only. |
| mean_inputs | Mean input count across wallet transactions; transaction shape; observed lists only. |
| mean_outputs | Mean output count across wallet transactions; transaction shape; observed lists only. |
| script_type_count | Distinct script types seen; script diversity; observed script only. |
| night_activity_ratio | Fraction of transactions in UTC hours 00–05; time pattern; observed UTC time only. |
| distinct_counterparty_count | Alias of distinct observed counterparties for explicit downstream use; observed addresses only. |
| round_amount_ratio | Fraction of wallet transactions with any output rounded to 0.01 BTC; amount regularity; observed outputs only. |
| change_output_ratio | Fraction of two-output wallet-spend transactions, a weak change-address heuristic; observed lists only. |
| fee_rate_z_score | Wallet mean fee minus dataset mean, divided by dataset fee standard deviation; relative fee; observed fees only. This is fee amount, not byte-normalized sat/vB. |
| script_type_entropy | Shannon entropy of wallet transaction script types; script diversity; observed scripts only. |
| linked_ip_count | Distinct correlated IPs; network context breadth; correlation rows only. |
| shared_asn_neighbor_count | Distinct ASNs with shared-ASN rule; infrastructure overlap; correlation rows only. |
| direct_link_count | Number of direct correlation rows; direct evidence coverage; correlation rules only. |
| inferred_link_count | Number of inferred/contextual correlation rows; weak evidence volume; correlation rules only. |
| first_seen_hour | UTC hour of first wallet transaction; timing context; observed timestamp only. |
| entity_cluster_size | Number of wallets in common-input cluster; inferred group size; observed inputs, with CoinJoin excluded. |
| entity_cluster_volume | Sum of input and output BTC over that cluster; inferred group volume; observed amounts only. |
| pattern_peeling | 0/1 candidate peeling-chain membership; detector evidence only. |
| pattern_coinjoin | 0/1 CoinJoin-like candidate membership; detector evidence only. |
| pattern_fanin | 0/1 fan-in candidate membership; detector evidence only. |
| pattern_fanout | 0/1 fan-out candidate membership; detector evidence only. |
| pattern_multihop | 0/1 rapid multi-hop candidate membership; detector evidence only. |
| pattern_burst | 0/1 burst candidate membership; detector evidence only. |

Pattern flags and common-input clusters are inferences, not identity or guilt. The 24 original columns remain the behavioral model input until Phase 3B evaluates changes to the model.
