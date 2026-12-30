# Output format templates

Use these templates when presenting results at each stage of the literature workflow. Adapt section headings to the language of the conversation (Russian or English) while preserving the structural elements and epistemic markers.

## Stage 1: Search execution and delegation

When direct shell access is available, execute `zotero-cli` and `scripts/lit_search.py` directly, read any immediately relevant full texts available in local Zotero, and present Stage 2 (and Stage 3 for locally available papers) directly.

When shell access is unavailable and search must be delegated to a CLI runner, provide the following self-contained command block:

~~~text
1. Check the local Zotero library for existing items and indexed full texts:
   powershell -NoProfile -Command "$env:PYTHONIOENCODING='utf-8'; zotero-cli search '<query>'; zotero-cli search --qmode everything '<query>'; zotero-cli search --mode semantic '<query>'"
2. Run the external federated literature search and citation graph expansion directly in the shell (batching multiple queries/seeds and redirecting stdout via `>` / `>>` without intermediate wrapper scripts):
   uv run .agents/skills/scientific-literature-workflow/scripts/lit_search.py search "<query1>" "<query2>" --limit 10 > <scratch_dir>/lit_dump.md
   uv run .agents/skills/scientific-literature-workflow/scripts/lit_search.py graph <seed_doi_1> <seed_doi_2> --mode both --limit 10 >> <scratch_dir>/lit_dump.md
3. For top external candidates, check whether they exist in local Zotero (`zotero-cli search "<Author Year>"`) and whether a PDF attachment is present (`zotero-cli get children <ITEM_KEY>`).
Report the candidate list with DOIs, URLs, Zotero ITEM_KEYs (if present locally), OA PDF links, and abstracts.
~~~

---

## Stage 2: Source triage

Every selected candidate must be a separate list item with a **clickable hyperlink** on the author/year/title header and an explicit availability badge (`[In local Zotero: ITEM_KEY]`, `[Open Access PDF]`, or `[External — PDF required]`).

**Template:**

> **Stage 2: Source Triage (Navigational — Full Texts Required for Verification)**
>
> **Available locally in Zotero / Open Access (ready for Stage 3 full-text reading):**
> - 🔗 **[Author et al., year — Article title](https://doi.org/10.xxxx/xxxxx)** `[In local Zotero: ITEM_KEY]`
>   *Venue, Citations: N.*
>   *Why it may be relevant (from abstract/metadata):* [1–2 sentences explaining what the abstract suggests and which question it addresses.]
>
> - 🔗 **[Author et al., year — Article title](https://doi.org/10.xxxx/yyyyy)** ([Open Access PDF](https://...))
>   *Venue, Citations: N, Seed overlap: K.*
>   *Why it may be relevant (from abstract/metadata):* [Reason for selection.]
>
> **External paywalled sources (only after `lit_search.py pdf-text <DOI>` returns no PDF — full text required from user):**
> - 🔗 **[Author et al., year — Article title](https://doi.org/10.xxxx/zzzzz)** `[External — PDF required]`
>   *Venue, Citations: N.*
>   *Why it may be relevant (from abstract/metadata):* [Reason for selection. `pdf-text <DOI>` returned no accessible PDF; please provide the PDF or add to Zotero to verify.]

**Prohibited vs. permitted phrasing at Stage 2:**
- ❌ *"As shown in [Author et al., 2021], the transition occurs at 1420 K…"* (if only abstract/snippet was seen and full text has not been read via `zotero-cli` or PDF)
- ❌ *"Search results confirm our hypothesis that…"*
- ✅ *"The abstract of [Author et al., 2021](https://doi.org/...) mentions DTA measurements up to 1600 K, suggesting it may contain the transition temperature. Full text is required to verify the exact value and sample purity."*

---

## Stage 3: Full-text analysis

Use this structure after reading the full text of one or more articles (via `zotero-cli outline` / `zotero-cli read --start-page ... --end-page ...` / `zotero-cli get fulltext` or from a user-provided PDF):

> **Stage 3: Full-Text Analysis of [Author et al., year] — "[Article Title]" (`Zotero: ITEM_KEY` / loaded PDF)**
>
> **Key findings (with exact anchors):**
> 1. [Finding 1 — citing exact section, page number, table, figure, or equation, plus experimental/computational conditions]
> 2. [Finding 2 — citing exact section, page number, table, figure, or equation]
> 3. [Methodological limitations, purity, or uncertainty noted in the text]
>
> **Verified parameters and claims:**
> - [Parameter / claim now confirmed by full-text evidence, with values and units]
>
> **Remains open / unverified:**
> - [Question or parameter not resolved by this text]

Always follow Stage 3 immediately with Stage 4 in the same response.

---

## Stage 4: Iterative deepening and stopping summary

After presenting Stage 3, propose concrete next steps across the three deepening axes:

> **Stage 4: Iterative Deepening Proposals**
>
> 1. **Citation chasing (`lit_search.py graph` / `zotero-cli related`):**
>    The analyzed text repeatedly cites **[Author et al., year]** (`DOI` or title) for [specific data/method]. We can run `lit_search.py graph <DOI> --mode both` and check local Zotero (`zotero-cli search`) to inspect foundational prior works and newer derivative studies.
> 2. **Re-evaluating Stage 1–2 candidates:**
>    In light of [finding from Stage 3], the previously deferred candidate 🔗 **[Author et al., year — Title](https://doi.org/...)** is now directly relevant because [reason].
> 3. **Refined search (`zotero-cli search` + `lit_search.py search`):**
>    The full text revealed the role of `[newly discovered term / intermediate phase / technique]`. We can run `zotero-cli search --qmode everything "<term>"` and `lit_search.py search "<new keywords>"`.
>
> | # | Proposed action | Rationale | CLI command / Input needed | Priority |
> |---|-----------------|-----------|----------------------------|----------|
> | 1 | [Action 1] | [Why] | `zotero-cli read ...` or `lit_search.py graph ...` | High |
> | 2 | [Action 2] | [Why] | `lit_search.py search ...` or user PDF | Medium |

### Final status summary (when stopping criteria are met)

> **Literature Workflow Status Summary**
> - **Full texts analyzed:** [N] articles ([Author, year] list with Zotero keys/DOIs).
> - **Verified findings and parameters:** [Bulleted summary of confirmed data with source attributions].
> - **Remaining boundaries / open gaps:** [What remains unstudied or uncertain in literature, if anything].
> - **Ready for next phase:** Proceed to manuscript drafting/editing or model integration.
