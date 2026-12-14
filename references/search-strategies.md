# Search strategies by task type

Use these operational playbooks to coordinate `zotero-cli` (local library and PDF full texts) and `scripts/lit_search.py` (external APIs and multi-seed citation graphs). For output templates at each stage, load `references/output-formats.md`.

## 1. Quick reconnaissance of a new topic

**Goal:** Understand the state of the art, check what is already in the user's Zotero library, and identify 5–10 foundational and recent papers.

**Execution sequence:**
1. **Local Zotero check:** Run `zotero-cli search "<topic keywords>"` and `zotero-cli search --mode semantic "<topic description>"` to see which papers and PDFs the user already has locally.
2. **External high-impact & recent sweeps:**
   - `lit_search.py search "<topic keywords>" --sort citations --limit 10`
   - `lit_search.py search "<topic keywords>" --year-from <current_year - 5> --sort citations --limit 10`
3. **Graph expansion from seeds:** Pick the 2–3 most relevant DOIs from steps 1–2 and run:
   ~~~bash
   uv run .agents/skills/scientific-literature-workflow/scripts/lit_search.py graph <DOI_1> <DOI_2> --mode both --limit 10
   ~~~
   Papers with `Seed overlap: 2` in `Prior Works` are the core methodological roots; papers with `Seed overlap: 2` in `Derivative Works` are the closest modern follow-ups.
4. **Triage & local resolution (Stage 2 → Stage 3):** Cross-check top candidates against `zotero-cli search`. Read locally available full texts via `zotero-cli get fulltext` or `zotero-cli read --start-page ...`, and present the triage list requesting user PDFs only for missing external works.

---

## 2. Comprehensive literature review (chapter or review paper)

**Goal:** Collect 30–50 relevant works across local Zotero and external databases, verify completeness via citation graphs, and extract comparative data from full texts.

**Execution sequence:**
1. **Decompose by subtopics:** Split the review scope into 3–5 thematic axes (e.g., synthesis routes, crystal structure, phase equilibria, transport properties, thermodynamic modeling).
2. **Local + external multi-query sweep:**
   - Query local Zotero (`zotero-cli search --qmode everything "<subtopic>"`, `zotero-cli annotations list` / `synthesize` if thematic tags or collections exist).
   - Run `lit_search.py search "<subtopic>" --limit 15 --output <scratch>/subtopic_N.md`.
3. **Completeness check via co-citation graph:** Select 3–5 anchor DOIs across the subtopics and run `lit_search.py graph <DOI_1> <DOI_2> <DOI_3> --mode both --limit 20` to catch foundational works using older nomenclature.
4. **Full-text analysis:** Read all locally available items via `zotero-cli` (`outline` + `read` or `get fulltext`) and request missing priority PDFs from the user in thematic batches.

---

## 3. Targeted parameter or method verification

**Goal:** Verify a specific numerical value (temperature, enthalpy, lattice parameter, kinetic constant) or experimental protocol against primary full texts.

**Execution sequence:**
1. **Local full-text search first:** Run `zotero-cli search --qmode everything "<substance/formula> <parameter>"` to locate exact mentions inside PDFs already stored in Zotero.
2. **Targeted page reading:** For matching Zotero items, run `zotero-cli outline <ITEM_KEY>` and `zotero-cli read --start-page <N> --end-page <M> <ITEM_KEY>` (or `zotero-cli get fulltext <ITEM_KEY>`) to inspect the exact table, figure caption, or experimental section.
3. **External verification & forward chasing:** Run `lit_search.py search "<substance> <property>" --limit 10` and `lit_search.py graph <PRIMARY_DOI> --mode derivative --limit 15` (or `zotero-cli related --direction citations <PRIMARY_DOI>`) to check whether subsequent works confirmed, refined, or corrected the reported value.
4. **Machine-readable datasets before PDF extraction:** Before attempting to digitize or parse parameter tables from article PDFs/SI, check `lit_search.py paper <DOI> --datasets`, official author software repositories, Zenodo/DataCite/GitHub, and package distributions for an authoritative machine-readable dataset (`.json`, `.csv`, `.cif`, `.dat`) and record its license. Extract numeric tables from PDFs only when no machine-readable primary release exists.
5. **Strict Stage 2–3 gate:** Never accept a numerical value from an abstract or secondary citation alone without inspecting the primary full text.

---

## 4. Resolving contradictions between sources

**Goal:** Determine why Author A (DOI 1) and Author B (DOI 2) report conflicting results and find comparative studies.

**Execution sequence:**
1. **Compare primary experimental conditions in full text:** Read the methods and results sections of both papers (via `zotero-cli read` / `get fulltext` if in Zotero, or from loaded PDFs), comparing sample purity, synthesis route, atmosphere, calibration standard, and measurement protocol.
2. **Joint derivative intersection:** Run `lit_search.py graph` with both conflicting DOIs as seeds:
   ~~~bash
   uv run .agents/skills/scientific-literature-workflow/scripts/lit_search.py graph <DOI_1> <DOI_2> --mode derivative --limit 20
   ~~~
3. **Inspect co-citing papers (`Seed overlap: 2`):** Any paper in `Derivative Works` with `Seed overlap: 2` cites *both* conflicting studies and is the highest-probability source for an explicit analysis of the discrepancy.
4. **Inspect shared roots (`--mode prior`):** Check whether the two studies relied on different reference assessments or structural models.

---

## 5. Novelty assessment ("Has anyone studied X?")

**Goal:** Establish whether a specific system, composition, reaction route, or phenomenon has been previously published.

**Critical epistemic rule:** Never conclude that a topic has never been studied based on a single phrasing or a single database. An absence claim is bounded strictly by the queries and databases actually executed.

**Execution sequence:**
1. **Local library sweep:** Search local Zotero across full texts (`zotero-cli search --qmode everything "<formula/system>"`) and semantic index (`zotero-cli search --mode semantic "<query>"`).
2. **External nomenclature expansion:** Run at least 4–6 separate `lit_search.py search` queries (`--source all`) covering:
   - Exact chemical formula and IUPAC/mineralogical names;
   - Broader parent class (e.g., general rare-earth sulfides if a specific binary/ternary seems absent);
   - Key method + system combinations.
3. **Neighborhood snowballing:** Take the 2–3 closest adjacent papers found in Steps 1–2 and run `lit_search.py graph <DOI_1> <DOI_2> --mode both --limit 20` (and `zotero-cli related`) to verify that no relevant work exists under unexpected titles in their reference or citation networks.
4. **Author trajectory check:** Run `lit_search.py search "<lead author surname> <system keyword>"` for the principal research groups active in the adjacent system.
5. **Report exact coverage:** List every executed query across `zotero-cli` and `lit_search.py` (`openalex`, `s2`, `crossref`, `arxiv`), identify the closest boundary works, read their full texts if in Zotero, and request full texts of any external boundary works to confirm the target regime was not covered inside a subsection or appendix.
