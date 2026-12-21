# ADR-0032: Speaker attribution is decided per **cluster**, not per utterance

- Status: accepted (2026-12-21)
- Affects: `prototype/wintalk/attribution.py` (new), `prototype/wintalk/session.py`, `prototype/ui/index.html`

## Background (a real meeting exposed the problem)

On 2026-12-21 a real meeting was replayed (four people around one microphone;
one of them remote, coming out of another computer's speakers). The left pane
showed **almost the entire meeting labelled as "me"**. The user's report:

> "The voices of two of them were recognised as me, and my own voice was
> recognised as someone else more often than not. Overall, essentially none of
> the three people's voices were told apart."

Measured on that session (local only):

| Metric | Value |
|---|---|
| Utterances | 363 (**all from the microphone track**; the system-audio track was silent) |
| Old system's verdict | 258 "me" / 105 "them" |
| People actually in the room | 4 (me + 3, one of them via speakers) |

## Root cause: the granularity was wrong (the model was fine)

The old logic (ADR-0026 §26.2) compared **each utterance** against the
voiceprint template with a fixed threshold. But CAM++ similarity **collapses
as the segment gets shorter** (measured on this machine):

```
same person: 3s=0.694  2s=0.468  1.5s=0.349  1.0s=0.238  0.7s=0.304
different person: 0.099
```

So with the 1–3 second segments that actually occur, similarity lands right
around the threshold; anything undecided fell into `unsure` — and **`unsure`
was rendered as "me"** in the left pane (ADR-0026's three-state design).
No amount of threshold tuning fixes this: it is a granularity problem, not a
calibration problem.

## Decision: cluster first, then decide identity

```
each utterance → 192-dim voiceprint vector
              → incremental clustering into speaker clusters (one per person)
              → compare the **cluster centroid** (the average of dozens or
                hundreds of segments) against "my template"
              → the verdict hangs on the **cluster** ⇒ every utterance in a
                cluster gets the same label
```

Cluster centroids are far more stable than single utterances (same meeting,
this machine):

```
centroid of one person's cluster ~ 0.66      different person's ~ 0.25
```

### Measured result (same meeting, 361 text-aligned samples used as ground truth)

| Cluster | Ground truth | Purity |
|---|---|---|
| Cluster B | speaker A (me) 215 / 226 | **95%** |
| Cluster G | speaker B 70 / 73 | **96%** |
| Cluster D | speaker C 59 / 62 | **95%** |

**Cluster purity 95%** (344/361) — telling people apart is achievable.

## Collateral finding: the template held **someone else's** voice

Comparing cluster centroids against the existing template (2 reference
segments):

```
cluster G (speaker B)  ↔ template 0.716   ← highest
cluster B (speaker A)  ↔ template 0.326
cluster D (speaker C)  ↔ template 0.332
```

⇒ the existing template had been recorded as **speaker B's** voice, matching
the user's own account: *"when I was recording the template, somebody else
interjected."*

That explains "all three of them are me": the template was speaker B ⇒
speaker B's cluster was labelled "me" (0.716) while the user's own cluster
(0.326) was labelled "them".

## Decisions

1. **Attribution becomes cluster-level** (`attribution.py`). This is the core
   of the ADR.
2. **An undecided cluster is never rendered as "me"**: a cluster must have
   4 seconds / 2 segments before it is judged, otherwise it shows
   "疑似对方 X" (suspected other).
3. **Manual correction works per cluster**: one click on "that's me" relabels
   **everything that person said**. With four people in the room, correcting
   utterance by utterance would take dozens of clicks; cluster-level takes a
   few. Marking a cluster as "me" also **demotes any other cluster that the
   voiceprint wrongly called "me"** — only one person can be you.
4. **Corrections feed back**: the cluster centroid is added to the template
   (or to the negative samples), making later verdicts better.
5. **"How many other people are here" comes from the same mechanism**: the
   number of clusters *is* the number of people — no second system.
6. **The enrollment flow gets a guardrail**: a template must be recorded with
   **only you** in the room. `tools/enroll_template.py` provides a clean
   recording flow with a consistency self-check that refuses to save a
   low-quality template.

## Consequences

- The left pane no longer shows a solid block of "me"; with N people in the
  room it shows N labels.
- A new "在场：…" (present) pill in the header opens a panel where any one
  person's identity can be corrected.
- The naming dialog must show what that cluster recently said (otherwise the
  user cannot tell whom they are naming — a reported problem).
- Duplicate alerts are collapsed (30-second window with a counter).
- Voiceprint embedding moved out of the session lock (40–70 ms per segment)
  so card generation is not blocked.

## Rejected alternatives

- **Just tune the threshold**: cannot fix a granularity problem (the
  short-segment similarity ceiling decides for you).
- **Require the user to record every participant's voiceprint**: unrealistic
  (the other party's audio often does not pass through this machine at all).
- **Let the LLM decide who spoke**: would ship audio off-device and is slow;
  attribution is an audio-domain problem and should be solved there.
