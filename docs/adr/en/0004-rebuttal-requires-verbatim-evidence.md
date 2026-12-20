# 4. Rebuttals require verbatim evidence; wording strength is gated by evidence strength

Date: 2026-12-18 · Status: accepted

## Background
Requirement: "notice shortcomings or errors in the other side's arguments in time, and help me phrase a rebuttal".

Academic state of the art (retrieved 2026-12): end-to-end automatic fact checking reaches **84.27% accuracy / 0.806 macro-F1** at best, but only for **written language, with unlimited time and web evidence** (AVeriTeC, ClaimCLAIRE, TrustNLP 2026); pure contradiction detection without external evidence is around 66%; human fact checkers score only 90.9% on comparable benchmarks. This project's input is spoken Chinese with ASR errors, over a speakerphone, on a second-scale budget.

→ Out of every ~6 "they are wrong" statements, about 1 may be a false positive — and the cost of a false positive is **accusing a client in public**.

## Decision
The rebuttal channel emits "point out the error + a rebuttal you can say out loud" (satisfying the requirement), but **wording strength is gated by evidence tier**:

- **Strong wording (e.g. "that contradicts …") only when**: the evidence is E1 (the other side contradicts themselves in this session) or E2 (it conflicts with a clause in our own documents), the comparison is **deterministic** (numbers, dates, amounts, deadlines, clause numbers, names), and it carries a **verbatim quote + speaker + timestamp/file name**.
- Without verbatim evidence, or when cross-session memory / external retrieval is required (E3/E4) → **must not enter the in-meeting rebuttal channel**; it is downgraded to a post-meeting "to be verified" list.
- The LLM is responsible only for wording and angle selection, **not for deciding what is true** (the decision is made by deterministic comparison).

## Consequences

- Far fewer rebuttals than "anything can be questioned"; in exchange, the confidence you can open with on the spot.
- Timestamps and speaker labels become prerequisites for rebuttals → FR-8 depends on FR-2 and cannot be built first.
- Needs a deterministic comparison rule set for E1 and E2 (number normalisation, date normalisation, clause-number extraction).

## Notes

- The evidence tiers E1–E5 and their enforcement are implemented in `wintalk/llm.py` (prompt rules 3–4) and checked mechanically by `wintalk/eval.py`.
