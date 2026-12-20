# 23. UI form: a local web app (Python service + browser page), no native client

Date: 2026-12-18 · Status: accepted (per ADR-0022 §22.5 this is an "adjustable implementation choice"; the standing instruction was "give a recommendation, follow it, and look at the result")

## Decision

- **UI = local web app**: the Python core serves HTTP + SSE; the browser opens `http://127.0.0.1:<port>/`.
- **No native client** (no Swift/AppKit window shell, no WKWebView packaging).

## Rationale

| Capability | Client-only? | How it is actually solved |
|---|---|---|
| Global hotkey (hide the panel in one press) | Yes | **The Swift capture helper** (which is resident anyway) captures the hotkey → asks the local service to switch to "minimal mode" |
| Window always on top | Yes | Same: the Swift helper can pin the window, or use a system API |
| Permission declarations | Yes | Not needed: capture permissions live in the Swift helper; the web page never touches an audio device |
| Fast iteration | No (clients are worse) | **Web pages iterate in seconds** |
| Shipping to other people later | — | The same page dropped into a WKWebView, **with zero front-end changes** |

⇒ The only things a client truly owns are the global hotkey and always-on-top, and both belong to the capture helper anyway; rewriting the whole UI for them (lifecycle / permissions / signing / releases) does not pay off.

## Consequences

- The front end stays **zero-build**: a single HTML file plus vanilla JS, with no npm build chain.
- The Swift helper gains two responsibilities: ① global hotkey; ② sending control commands to the local service (switching to minimal mode).
- **Adjustable**: if the browser page later feels insufficient (multiple windows, always-on-background, offline start-up), evaluate a WKWebView shell then — the front end does not need rewriting.

## Appendix: hotkey behaviour convention (with ADR-0010)

- The hotkey **only switches to a temporary "minimal mode"** (e.g. the two columns collapse into a narrow strip). It does **not** attempt any "disguise that fools screen sharing" — v1 explicitly does not handle screen sharing (0010); the hotkey is for temporarily collapsing the right column, i.e. ordinary interface control.
- Minimal mode still shows an explicit "recording" indicator (ADR-0020 §20.5 failure-visibility convention: silent degradation is not allowed).
