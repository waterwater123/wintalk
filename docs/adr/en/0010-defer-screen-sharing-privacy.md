# 10. Screen-sharing scenario: out of scope for v1

Date: 2026-12-18 · Status: accepted

## Background
Once the UI is fixed as a **regular-sized two-column main window** (ADR-0005 v2), one boundary has to be made explicit: a primary use case is holding meetings on this machine via WeChat / DingTalk / Tencent Meeting, where sharing the screen is a common action. The two-column panel is part of the screen content, so once shared it may be visible to the other side.

## Decision

1. **v1 does not handle the screen-sharing scenario**: no window exclusion, no form of invisible window, and no change to the capture path for screen sharing. The requirement-document line "the other side cannot see it while the screen is shared" is **deleted** and replaced by an explicit **non-goal**: this product does not provide any ability to hide its interface.
2. **The UI is simplified accordingly**: the right column does not need a "how to degrade while sharing" multi-mode design; in v1 the right column **always produces cards**. The ADR-0005 §5.4 conclusion on window placement stands.
3. **Responsibility lies with the user**: this ADR does not remove the exposure surface, it moves it outside the product's scope. Known exposure surfaces: ① sharing the whole screen or desktop; ② other people being in a position where they can see the screen directly. Item ② is unrelated to whether the screen is shared, and a two-column panel is more conspicuous than a small floating window.
4. **Reopening triggers** (reopen this ADR rather than patching it, if any of these hold):
   - screen sharing is needed in real use;
   - "on-site with the client / single screen while travelling" becomes the main usage environment;
   - the product moves from personal use to distribution to other people (at which point user discretion can no longer be relied on).

## Consequences

- The technical cost of window exclusion is **not yet verified**. Two claims that appeared in earlier documents ("it's a small change" / "it's additional work") have **no measured basis and must not be cited**. If this ADR is reopened, the cost must be validated technically first and recorded as verification item **V4**.
- An interface question unrelated to this ADR but still open: how to divide a two-column layout and a meeting window on a single 14-inch screen (see ADR-0022 §22.5) — it still holds even when the screen is not shared.
- "Out of scope" is a **product-scope decision**, not a security conclusion. The screen-sharing capture path and ADR-0006's CoreAudio tap (audio only) are two independent things; implementing one must not be assumed to complete the other.
