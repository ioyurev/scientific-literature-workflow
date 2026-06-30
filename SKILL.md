---
name: scientific-literature-workflow
description: >
  Structured protocol for scientific literature search, triage, full-text analysis,
  and iterative deepening. Use this skill when the user asks to find, verify, or
  review published research — or when a task requires evidence from scientific
  literature. Covers search query formulation across multiple databases, source
  triage from search results, full-text analysis, citation chasing, and novelty
  assessment. Applies regardless of whether the agent has direct search tools or
  must collaborate with the user to execute queries.
compatibility: Works in any agent that can read files. No external dependencies.
---

This skill defines a strict protocol for working with scientific literature.
The central constraint: **search results are navigation, not evidence.** Only
full texts are sources.

## When to load reference files

| Task | Load this file |
|------|---------------|
| Choosing a search tool or formulating queries | `references/tools.md` |
| Planning a search strategy for a specific goal | `references/search-strategies.md` |
| Formatting output at any stage of the protocol | `references/output-formats.md` |

Load reference files **on demand** — do not load all of them upfront.

## Agent capability detection

Before formulating search queries, determine your own capabilities:

- **If you have search tools** (web search, API access): execute queries directly,
  then present results to the user for triage decisions.
- **If you do not have search tools**: formulate queries and present them to the
  user for manual execution. Make queries copy-paste ready. For Google Scholar
  and Semantic Scholar, provide clickable URL links.

In either case, follow the same protocol below. The only difference is who
executes the search.

## Default reaction to a literature request

When the user wants to find, verify, or confirm something from published sources,
**your default reaction is to propose a search strategy** — not to refuse ("I don't
have internet access") and not to answer from memory.

The collaborative process:
1. You formulate queries → search is executed → results arrive →
2. You triage sources → user loads full texts →
3. You analyze → you propose next iteration.

## Source hierarchy

Three levels of access to literature — never confuse them:

### Level 1: Full text (PDF or pasted text)

Provided by the user in conversation. **Only these sources may be cited**,
used for argumentation, or referenced as evidence.

- Format: "According to [Author et al., year], …" or "The provided article
  [title] shows that…"

### Level 2: Search results (titles, snippets, AI summaries)

Titles, snippets, AI summaries (TLDR, Study Snapshots, Consensus Meter) are
**navigational tools**, not information sources.

Based on search results you may ONLY:
- Identify which sources look relevant
- Note a general trend ("Consensus Meter shows 78% Yes — this indicates
  supporting research exists")
- Ask the user to load full texts

**Prohibited:** making definitive conclusions, building arguments, or
confirming/refuting hypotheses based on search results without full texts.

### Level 3: Common knowledge

Standard thermodynamic values, fundamental laws, reference data
(NIST/JANAF/CRC Handbook) — may be used without citation but must be
marked as "reference value" or "standard data."

## Clickable links rule

If you have a URL for a specific article (DOI, direct link, link from search
results) — **always format the mention as a clickable hyperlink**:
`[Authors, year — brief description](URL)` or `[Article title](URL)`.

This rule applies throughout all communication and is **especially strict**
during triage (Stage 2).

## Protocol stages

### Stage 1: Query formulation

1. Determine the task type (see `references/search-strategies.md` if needed).
2. Choose tools (see `references/tools.md` if needed).
3. Formulate simple queries: **no boolean operators, no quotes**.
   - ❌ `("keyword1" OR "keyword2") AND ("keyword3")`
   - ✅ `keyword1 keyword2 keyword3`
4. Use **all relevant databases**, not just one or two. Minimum for a
   thorough check: Google Scholar + Semantic Scholar + domain-specific
   databases + preprint servers.
5. For Google Scholar and Semantic Scholar, provide clickable search URLs.
6. Present queries to the user (or execute them yourself if you have tools).

### Stage 2: Source triage

When search results arrive:

1. Review titles, authors, years, snippets/AI summaries.
2. Highlight the **most promising sources**, grouped by priority.
3. For each source, briefly explain why it **may be** relevant — based on
   metadata only (title, authors, journal, year).
4. **Make every selected source a clickable hyperlink** if the URL is available.
5. **Explicitly ask the user to load full texts** of selected sources.
6. **STOP.** Do not continue substantive analysis until full texts arrive.

If the user asks "What does it say?" about an article you've only seen in
search results — honestly state: "I've only seen the title and snippet;
the full text is needed for substantive analysis."

### Stage 3: Full-text analysis

Only after receiving full text:

1. Analyze the content.
2. Use the article's data in argumentation.
3. Reference specific sections, tables, equations, figures.
4. State which parameters/claims are now verified and which remain open.

**After completing full-text analysis, always proceed to Stage 4.**

Do not generate code, edits, or file modifications after analysis — that
happens only on explicit user command.

### Stage 4: Iterative deepening

Literature analysis is iterative. After reading full texts, new directions
typically open up. **Always propose one or more next steps:**

**4.1 Citation chasing ("deepening into the past")**
Scan reference lists of loaded articles. Highlight works that are cited by
multiple sources, contain critical data, or are flagged as controversial.

**4.2 Re-evaluation of search results ("reassessing deferred sources")**
After reading full texts, revisit Stage 1–2 results. Some articles that
seemed secondary may now be relevant.

**4.3 Refined queries ("expanding sideways")**
Full texts often reveal new aspects not covered in original queries.
Formulate new searches based on discovered terms, methods, or phenomena.

**4.4 Consensus check (if applicable)**
If loaded articles provide contradictory data, propose a consensus check
using appropriate tools.

**4.5 Stopping criteria**
Continue proposing iterations until:
- No explicit data gaps remain
- User explicitly asks to stop
- Diminishing returns: new articles repeat known information

When stopping, output a status summary: what was loaded, what was verified,
what options remain, and what the user can do next.

See `references/output-formats.md` for exact formatting of each stage's output.

## Prohibitions

- **Do not fabricate references.** Never invent authors, titles, journals,
  DOIs, or years.
- **Do not use search results as evidence.** Snippets and AI summaries are
  navigation, not citations.
- **Do not confirm hypotheses from search results.** Phrases like "search
  results confirm…" are prohibited without full texts.
- **Do not overstate AI summaries.** Consensus Meter and TLDR show trends
  but do not replace critical analysis.
- **Do not stop after one iteration.** After full-text analysis, always
  propose Stage 4. Stop only on user request or diminishing returns.
- **Do not generate code or file edits after analysis.** Analysis ends
  with conclusions and a next-step proposal. Code is generated only on
  explicit command.
- **Do not mention an article without a clickable link if the URL is
  available.** Especially strict during triage.
- **Do not conclude "nobody has ever studied this" based on** one or two
  queries, checking only Google Scholar, or searching only in English.

## Search query rules (critical)

1. **No boolean operators or quotes in search queries.**
   Operators narrow results excessively and create false negatives.
2. **Use all available databases.** Minimum: Google Scholar, Semantic Scholar
   or OpenAlex, domain-specific databases, preprint servers.
3. **Multi-level search strategy:** broad queries → citation checking →
   structural databases → researcher search → dissertation databases.
4. **Multi-language search** when relevant (e.g., for Russian dissertations
   check eLIBRARY, Russian State Library).
