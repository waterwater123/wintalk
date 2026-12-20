# 2. Three boundaries for stance-aware answers

Date: 2026-12-18 · Status: accepted

## Decision

1. **Silent biasing (allowed, but must leave a trace)**: verified facts may decide what to say first, what to emphasise and what to leave out; the answer card must display "not mentioned: this fact" — it only reminds, it never fills in.
2. **Strategic proposals (allowed, must be marked)**: conceding, trading, counter-proposing and **counter-questioning** are strategy, not fact. All of them are emitted through the `[square brackets]` channel (reusing the existing "needs your authorisation / fill in per reality" semantics rather than adding a new visual channel).
3. **Unquantified advantage claims (forbidden)**: numbers, dates, prices, commitments and client names without a source are wrapped in `[square brackets]`; they are **not let through merely because they favour you**.

A new P0 field `counterparty`: `client / internal manager / internal colleague / supplier / unknown`; when it is `unknown`, stance strength drops to purely neutral. A Tier A answer may be offered as two selectable cards: the answer itself and a counter-question variant.

## Rationale
G2 ("do not fabricate") structurally conflicts with "help me win this argument", so the dividing line must be **"does this introduce a new fact"**, not "does this favour me". Item 2 is this project's differentiating value (open-source stance implementations: 0), but it introduces an **unexecuted intention**, whose risk is equivalent to a commitment — hence it is handled side by side with facts.

## Consequences

- A fact/strategy binary marker has to run through the prompt, the validation layer and the UI.
- The "not mentioned" reminder increases the information density of the panel — a known cost, explicitly accepted.
