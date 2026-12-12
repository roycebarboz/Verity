---
target: the Verity chat UI
total_score: 24
max_score: 40
na_heuristics: 
p0_count: 1
p1_count: 2
target_identity: "file:/Users/royceb/Desktop/Verity/frontend/src/components/Chat.tsx"
target_fingerprint: "sha256:2ab06a134dc9230c3c843dbc0eac84e4a8c075626a06a35600c8084ffcda79b2"
target_path: /Users/royceb/Desktop/Verity/frontend/src/components/Chat.tsx
timestamp: 2026-11-06T02-51-14Z
slug: frontend-src-components-chat-tsx
---
Method: dual-agent. Design review from source only; detector 0 findings; browser step skipped (no automation tool).

Score 24/40 (Acceptable). H1 2, H2 3, H3 2, H4 3, H5 3, H6 2, H7 2, H8 3, H9 3, H10 1.

Specificity: system is authored (The Careful Clerk) but the screen is category-interchangeable; no citation/provenance in UI or protocol (ChatMessage {role,text}; no source SSE event).

Priority issues:
- [P0] No citations or provenance anywhere (shape, bolder)
- [P1] Escalation is a dead-end "closed" state, not a designed outcome (clarify, layout)
- [P1] Answers render as flat unscannable text; 14px vs 16px mismatch (typeset)
- [P2] Thin status, empty and help states; no Stop; no AI disclosure (onboard, clarify)
- [P3] Conversation-control loose ends: reload loses thread, no undo, partial reply beside error (harden)

Persona flags: Sam (no speaker identity in log; role=alert inside aria-live log; h1 in nav), Casey (autofocus opens keyboard; narrow bubbles; single-line input; iOS keyboard untested), Refund Customer (ineligible with no policy shown; composer vanishes on Escalation).
