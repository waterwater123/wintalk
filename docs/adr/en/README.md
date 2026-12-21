# ADRs — English

English translations of the architecture decision records in [`docs/adr/`](../).

The Chinese originals remain the canonical version; each Chinese ADR links back here.
Translation is in progress — the list below shows what is done so far.

| ADR | Title | Chinese |
|---|---|---|
| 0001 | Question detection is split into two tiers (A/B) | [中文](../0001-two-tier-cue-gating.md) |
| 0002 | Three boundaries for stance-aware answers | [中文](../0002-stance-boundaries.md) |
| 0003 | Python core + Swift audio helper | [中文](../0003-python-core-swift-audio-helper.md) |
| 0004 | Rebuttals require verbatim evidence | [中文](../0004-rebuttal-requires-verbatim-evidence.md) |
| 0010 | Screen sharing: out of scope for v1 | [中文](../0010-defer-screen-sharing-privacy.md) |
| 0023 | UI form: a local web app | [中文](../0023-ui-form-web-vs-native.md) |
| 0025 | Repeatable session lifecycle, voiceprint gating, sound self-check | [中文](../0025-session-lifecycle-and-voiceprint-gate.md) |
| 0026 | Voiceprint gating fixes (three states, adaptive thresholds, profiles) | [中文](../0026-voiceprint-gate-and-profile-library.md) |
| 0029 | Pre-meeting preparation and local knowledge | [中文](../0029-premeeting-prep-and-local-knowledge.md) |
| 0030 | Keep the most recent meeting recording | [中文](../0030-keep-last-meeting-recording.md) |
| 0032 | Speaker attribution is decided per cluster, not per utterance | [中文](../0032-cluster-level-speaker-attribution.md) |

## Conventions used in the translations

- Terminology follows `README.en.md`: answer card, cue, evidence tier, voiceprint, capture helper, post-meeting minutes, telemetry.
- `ADR-0007` L0/L1/L2, `ADR-0013` T1a/T1b/T2/T3 and the evidence tiers E1–E5 keep their identifiers verbatim.
- Chinese quotations inside an ADR are translated, with the original term in parentheses on first use when it is a project-specific term.
