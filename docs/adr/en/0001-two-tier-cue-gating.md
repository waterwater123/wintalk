# 1. Question detection is split into two tiers (A/B), not a single decision

Date: 2026-12-18 · Status: accepted

## Background
FR-3 originally asked for "recall ≥85% on indirect questions, ≤5 false alarms per minute". Two problems:

1. On the AMI six-category **addressee task, human annotators agree only at 66.6% macro-F1**; the strongest multimodal LLM reaches 61.4% (below the traditional SVM's 65.1%), and adding audio yields almost no gain — only about 20% of turns carry an explicit addressee tag. Therefore "recall ≥85% on implicitly addressed questions" is *above human agreement* and cannot be used as an acceptance criterion.
2. Measured meeting turn density is about 9.8 turns/min and the "addressed to me" base rate is about 13%, so there are only **12–30 real cues per hour**. Allowing 5 false alarms per minute = 300 per hour, i.e. ~5.4% precision — the product would be unusable.

## Decision
Split into two tiers, each with its own metric:

- **Tier A — automatic answer**: only explicitly addressed turns. Recall ≥85%, **false triggers ≤4 per hour and precision ≥85%**.
- **Tier B — passive hint**: implicit or group-directed turns are only flagged, never popped. **≤15 per hour**, with no recall floor.

## Consequences
- Implicit questions will be missed (expected behaviour, not a bug).
- Requires a dual-channel design whose thresholds can be tuned independently, plus "false triggers per hour" telemetry (otherwise the metric cannot be falsified).
- Rejects the "single confidence threshold" approach: it cannot satisfy both tiers' requirements between false alarms and missed answers.

## Notes
- The Tier A threshold is calibrated against the real meeting recording, not against a synthetic set; see `docs/benchmarks/2026-12-19-real-recording.md`.
