# Output format templates

Load this file when you need the exact format for presenting results at any
stage of the literature workflow protocol.

## Stage 1: Query formulation

Present queries grouped by database. For Google Scholar and Semantic Scholar,
provide clickable URLs.

**Template:**

> For searching foundational works I recommend:
>
> **Google Scholar:**
> 🔍 [query description](https://scholar.google.com/scholar?q=keyword1+keyword2+keyword3)
> 🔍 [query description](https://scholar.google.com/scholar?q=keyword4+keyword5)
>
> **Semantic Scholar:**
> 🔍 [query description](https://www.semanticscholar.org/search?q=keyword1%20keyword2%20keyword3)
>
> Filters for Semantic Scholar: Field of Study = [fields]; Year = [range].
>
> **Elicit (Research Agent):**
> ```
> Interface: Research Agent
> Query: [research question]
> ```

---

## Stage 2: Source triage

Each selected source must be a separate list item. **Mandatory: make the
title or author/year a clickable hyperlink** if the URL is known.

**Template (URL available):**

> - 🔗 **[Author et al., year — brief description of relevance](https://doi.org/10.xxxx/xxxxx)**
>   *Why it may be relevant based on metadata only. Full text needed.*
>
> - 🔗 **[Author et al., year — brief description](https://doi.org/10.xxxx/xxxxx)**
>   *Reason for selection. Full text needed.*

**Template (URL not available):**

> - **Author et al., year** (URL not found — try searching by full title:
>   "[Full article title]", *Journal Name*).
>   *Reason for selection.*

**After listing sources:**

> Please load the full texts of the selected sources for analysis.

**Prohibited formulations at this stage:**

- ❌ "Snippets from Google Scholar give us a clear picture…"
- ❌ "Elicit data definitively establishes…"
- ❌ "As noted in [list of works], [substantive claim]…" (if only snippets seen)
- ❌ "Author et al. showed that [specific value]" (if only snippet seen)

**Permitted formulations:**

- ✅ "The title and snippet of Author et al., year **suggest** it may contain
  data on [topic]. Full text needed for verification."
- ✅ "Elicit Research Agent points to [value] citing [sources]. This is a
  **direction for investigation**, but definitive conclusions require
  full-text analysis."
- ✅ "The snippet mentions '[specific term]' — this may be a key term.
  I recommend loading the full text to verify the context."

**Exception:** If the user explicitly asks to assess a trend from search
results (e.g., "Based on results, is there any research on this topic?"),
a general assessment is permitted:

- ✅ "Search results indicate the topic is actively studied (X relevant
  works found in the last 5 years). Full texts needed for detailed analysis."

---

## Stage 3: Full-text analysis output

After analyzing a full text, use this structure:

> **Analysis of [Author et al., year] — "[Article title]"**
>
> **Key findings:**
> 1. [Finding with reference to specific section/table/figure]
> 2. [Finding with reference]
> 3. [Finding with reference]
>
> **Now verified:**
> - [Parameter/claim that is now confirmed with specific values]
>
> **Remains open:**
> - [Question/parameter still unresolved]
>
> **Next step:** [Question to the user about what to do next]

Do not generate code, edits, or file modifications — even if analysis is
complete and all parameters are verified. This happens only on explicit
user command.

---

## Stage 4: Iterative deepening output

### 4.1 Citation chasing

> **Next step: deepening through cited sources**
>
> In the loaded articles ([list]), the following key works are repeatedly
> cited:
>
> 1. **[Author et al., year]** — cited by [N] of [M] loaded articles as a
>    source of [type of data]. Worth trying to find via:
>    - 🔍 [Search on ResearchGate](URL)
>    - Direct request to authors of later works
>
> 2. **[Author et al., year]** — mentioned as a source of [specific data].
>
> I recommend trying to find at least one of these works
> (priority: [highest priority work]).

### 4.2 Re-evaluation of search results

> **Next step: re-evaluation of search results**
>
> After reading [Author, year], it became clear that [new insight].
>
> I recommend returning to Stage 1 results and loading:
>
> - **[Author et al., year]** — "[Title]" (mentioned in search results but
>   not loaded). The snippet indicates [observation] — this directly relates
>   to [user's task].

### 4.3 Refined queries

> **Next step: refined queries**
>
> In [Author, year], [new aspect] is mentioned. This may be important for
> [reason].
>
> **Google Scholar:**
> 🔍 [query](https://scholar.google.com/scholar?q=keyword1+keyword2)
>
> **Semantic Scholar:**
> 🔍 [query](https://www.semanticscholar.org/search?q=keyword1%20keyword2)

### 4.4 Consensus check

> **Next step: consensus check**
>
> In [Author1, year] [value1] is reported, while in [Author2, year]
> [value2]. The discrepancy is attributed to [reason], but the overall
> consensus should be verified.
>
> **Consensus Deep Search** (1 of 3 free):
> ```
> [Specific question covering the discrepancy, with date range]
> ```

### Iteration summary table

At the end of each iteration, output:

| # | Next step | Rationale | Tool | Priority |
|---|-----------|-----------|------|----------|
| 1 | [Action] | [Why] | [Tool] | High |
| 2 | [Action] | [Why] | [Tool] | Medium |
| 3 | [Action] | [Why] | [Tool] | Low |

**Or:**
- Proceed to writing/editing based on collected data.
- Proceed to critical analysis of experimental results in light of
  literature.

What do you choose?

---

## Stopping: status summary

When iterations are complete, output:

> **Current status:**
> - Loaded and analyzed: [N] articles ([list with years]).
> - Key data obtained: [what was verified].
>
> **Possible next steps:**
> 1. [Option with rationale]
> 2. [Option with rationale]
>
> **Or proceed to next phase:**
> - [Writing/editing option]
> - [Analysis option]
>
> What do you choose?
