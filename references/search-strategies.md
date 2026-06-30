# Search strategies by task type

Load this file when you need to plan a search strategy for a specific goal.

## Quick reconnaissance of a new topic

**Goal:** Understand what is known, find 5–10 key works.

**Strategy:**
1. **Semantic Scholar / Scholar Labs** → conceptual query → select key
   relevant articles.
2. **Consensus Quick Search** → check consensus on key questions.
3. **ResearchRabbit** → add seeds → find Prior Works (foundational) and
   Derivative Works (recent).

**Template recommendation to user:**

> For quick reconnaissance I recommend:
>
> 1. **Semantic Scholar** (conceptual search):
>    ```
>    [Research question in natural language]
>    ```
>    Filters: Field of Study = [relevant fields]; Year = [range].
>    Sort: Most Influential.
>
> 2. **Consensus Quick Search**:
>    ```
>    [Yes/no question about the topic]
>    ```
>    Check Consensus Meter and Quick Summary.
>
> 3. **ResearchRabbit**:
>    Add seed articles from step 1 → open tabs:
>    - Prior Works (foundational)
>    - Derivative Works (recent)
>
> Load full texts of selected articles for analysis.

---

## Literature review (dissertation/article)

**Goal:** Find 30–50 articles, extract data, create a table, write a review.

**Strategy:**
1. **Google Scholar / Semantic Scholar** → comprehensive coverage (keywords
   + filters).
2. **Elicit Find Papers** → create a table with Custom Columns (methods,
   results, limitations).
3. **Consensus Deep Search** (1 of 3 free) → automated review of ~50
   articles.
4. **ResearchRabbit** → citation graph to check completeness (any important
   works missed?).

**Template recommendation to user:**

> For a literature review I recommend a combined strategy:
>
> **Stage 1. Search (Google Scholar + Semantic Scholar):**
> - Google Scholar: `[broad keywords for the topic]`
> - Semantic Scholar: conceptual query + filters (Field, Year, Open Access)
> - Select relevant articles.
>
> **Stage 2. Data extraction (Elicit):**
> - Interface: Find Papers
>   ```
>   [Research question with scope and date range]
>   ```
> - Create Custom Columns:
>   - [Column 1 relevant to topic]
>   - [Column 2 relevant to topic]
>   - Main findings
>   - Limitations
>
> **Stage 3. Automated review (Consensus Deep Search, 1 of 3):**
> ```
> [Broad review question with date range]
> ```
>
> **Stage 4. Completeness check (ResearchRabbit):**
> - Add most-cited articles as seeds.
> - Check References / Cited by — any methodologically important works
>   missed?
>
> Load full texts for detailed analysis.

---

## Systematic review (PRISMA)

**Goal:** Complete coverage, screening, data extraction, risk of bias.

**Strategy:**
1. **Google Scholar** → comprehensive (including grey literature).
2. **Semantic Scholar** → semantic search + Highly Influential Citations.
3. **Elicit Find Papers** → filters by Study type (RCT, Systematic Review)
   + screening table.
4. **Elicit Pro or Covidence** (if available) — automated screening,
   extraction forms, risk of bias.

---

## Long-term monitoring

**Goal:** Automatically receive new publications on a topic.

**Strategy:**
1. **Semantic Scholar Research Feeds** → create topic folders → enable Feeds.
2. **Google Scholar Alerts** → for specific terms.
3. **ResearchRabbit** → add seeds → configure Digest and Alerts.
4. **OpenAlex API** → programmatic download of new articles
   (filter by `from_updated_date`).

---

## Bibliometric analysis

**Goal:** Citation graph, collaboration map, institutional productivity.

**Strategy:**
1. **OpenAlex API** → download metadata with filters (countries,
   institutions, years, citation count).
2. **Python/R** → build citation graph, collaboration map.
3. **Semantic Scholar** → Highly Influential Citations for qualitative
   analysis.
4. **ResearchRabbit** → graph visualization for presentations.

---

## Novelty assessment

**Goal:** Determine whether a specific research question has been studied.

**Critical rules:**
- **Never conclude "nobody has ever studied this"** based on one or two
  queries, checking only Google Scholar, or searching only in English.
- Use a multi-level strategy:
  1. Broad keyword queries (3–5 keywords) across multiple databases.
  2. Check ALL citations of key works found.
  3. Search domain-specific structural databases (if applicable).
  4. Search for active researchers in the area.
  5. Check dissertations and grant databases.
- For non-English-language research, check local databases
  (e.g., eLIBRARY and Russian State Library for Russian dissertations).

**Template recommendation to user:**

> To assess novelty I propose searching the following databases:
>
> [List of simple queries WITHOUT operators for 5–7 different databases]
>
> Please execute these queries and provide:
> - Titles of relevant articles
> - Screenshots of the first 3–5 pages of results
>
> Only after receiving results can I assess scientific novelty.
