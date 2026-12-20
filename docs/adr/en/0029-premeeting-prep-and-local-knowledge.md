# 29. Pre-meeting preparation: topic / background material / Obsidian / hotwords

Date: 2026-12-19 · Status: accepted

Requirement: before a meeting, set the topic, enter or upload background material, point at an Obsidian knowledge base, and pre-load hotwords — all to improve answer quality.

## 29.1 Why now

ADR-0021 deferred the knowledge base until "after the flow works end to end"; the prototype now runs end to end (ASR → attribution → card → minutes), so the background has to be wired into answer generation. This does not overturn 0021 — it cashes in its trigger condition.

## 29.2 The four settings (pre-meeting panel)

| Setting | Purpose | Where it lands |
|---|---|---|
| **Meeting topic / goal** | The baseline stance for answers (the "destination" of the navigation model in ADR-0012 §12.5) | `prep.topic` |
| **Background notes (pasted)** | My wording, stance, constraints | `prep.notes` |
| **Background material (uploaded)** | Résumé / quote / contract clauses / project documents → retrievable and source-tagged | `prep.docs[]` |
| **Obsidian vault (optional)** | Local knowledge base, reads `.md` only | `prep.vault_docs[]` |
| **Hotwords** | Same storage as ADR-0027 | `terms` |

## 29.3 Retrieval rules (v1: keyword scoring, not vector search)

- tokenisation: Chinese 2-grams + English words (no extra dependencies);
- scoring: number of token hits (longer tokens weigh more) + title hits + whole-sentence hits;
- top-5 snippets per question, each ≤700 characters, total injected ≤2400 characters;
- **hit snippets put their source into the card's `sources`** ⇒ this is the first time ADR-0022 §22.1's "source labelling" has something real behind it.

Measured (pre-meeting material = "quote sheet.md" with "sample amount / 16 weeks", topic = "cannot be pushed to four weeks of delivery"): asking "can this quote be pushed to four weeks of delivery" ⇒ the answer quotes the sample amount and 16 weeks directly, `sources: ['quote sheet.md']`, `needs_verify=false`.

## 29.4 Privacy and cost

- Everything stays local: files are read from the local disk, the index is written to `~/.wintalk/`, **nothing goes to the cloud**;
- uploads go browser → text → POST to the local service ⇒ **no PDF/DOCX parsing** (it would need extra dependencies; the user pastes the key content first);
- Obsidian index limits: 2000 documents / 8000 characters per document / 4M characters in total;
- the index is a **snapshot** (it does not follow the vault live); re-click "index" before a meeting.

## 29.5 Explicitly out of scope

- no cross-meeting memory (already closed by ADR-0022 §22.4); this ADR's "pre-meeting material" is **filled in fresh before each meeting** and does not accumulate into a client dossier;
- no vector search / re-ranking (at prototype stage the goal is "cite the right passage").
