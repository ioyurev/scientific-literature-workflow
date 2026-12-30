---
name: scientific-literature-workflow
description: Structured protocol and CLI workflow for scientific literature search, citation graph expansion, source triage, and full-text analysis using local Zotero (zotero-cli) and external scholarly APIs (scripts/lit_search.py across OpenAlex, Semantic Scholar, Crossref, arXiv, and DataCite). Use this skill whenever a task requires finding, verifying, or reviewing published research, checking whether a topic or system has been studied, chasing citations (prior and derivative works), locating linked crystal structures or datasets, or reading and analyzing scientific papers. Trigger even when the user says only find papers on X, has anyone studied Y, check what this article says, or expand references from this DOI. Not for formatting an existing BibTeX file, validating DOIs already in a manuscript bibliography, or prose style editing without literature analysis.
metadata:
  context-categories: |
    code:
      title: "Код"
      description: "CLI-скрипт lit_search.py и клиенты OpenAlex/S2/Crossref/arXiv/DataCite/OpenAIRE (scripts/)"
      patterns:
        - scripts/**
    tests:
      title: "Тесты"
      description: "Unit-тесты CLI-клиентов и кэша скилла scientific-literature-workflow (tests/)"
      patterns:
        - tests/**
    configs:
      title: "Конфиги и метаданные"
      description: "Конфигурация сборки, линтинга, pre-commit, Git-атрибутов и игнорирования скилла scientific-literature-workflow"
      patterns:
        - pyproject.toml
        - .pre-commit-config.yaml
        - .gitignore
        - .gitattributes
---

# Scientific Literature Workflow

This skill enforces a strict epistemic boundary: **search results and abstracts are navigation, not evidence.** Only full texts may be cited or used to establish scientific facts and numerical parameters.

## Reference files — load on demand

| Task | Load this file |
|------|---------------|
| CLI flags and syntax for `zotero-cli` (local library/PDFs) and `scripts/lit_search.py` (external APIs) | `references/tools.md` |
| Planning multi-step search routes (reconnaissance, review, contradiction check, novelty) | `references/search-strategies.md` |
| Formatting output at each stage (triage lists, full-text reports, Stage 4 tables) | `references/output-formats.md` |

Load reference files on demand (do not load all of them upfront). All relative paths in this skill resolve against `.agents/skills/scientific-literature-workflow/`.

## Execution rules

Never ask the user to manually run keyword searches or build citation graphs in a browser. All discovery, local library lookup, and full-text reading from Zotero are executed via CLI tools:

- **Shell-enabled environment:** Run `zotero-cli` and `uv run .agents/skills/scientific-literature-workflow/scripts/lit_search.py ...` directly in the shell, verify which candidates already have full texts in local Zotero, read those full texts via `zotero-cli`, and request user PDF uploads only for missing paywalled papers.
- **Read-only or delegated environment (no direct shell access):** Delegate the exact CLI commands directly in the shell (`zotero-cli` and `scripts/lit_search.py`, batching multiple queries/DOIs in a single CLI invocation and redirecting `stdout` via `>` / `>>` to a dump file in the session temporary directory, without creating wrapper scripts that spawn `lit_search.py` via `subprocess`) so the executing runner checks local Zotero availability and returns Stage 2 triage records or Stage 3 full-text extracts.

## Available CLI tools

### 1. Local Zotero library and full-text reader (`zotero-cli`)

Used for searching the user's curated local library and reading attached PDFs/full texts directly:
- `zotero-cli search "<query>"` — search local items by title/creator/year (`--qmode everything` searches inside indexed PDF full texts; `--mode semantic` runs semantic search; `--mode citekey` looks up by citation key).
- `zotero-cli get metadata <ITEM_KEY>` / `zotero-cli get children <ITEM_KEY>` — inspect item metadata and find child PDF attachment keys.
- `zotero-cli outline <ITEM_KEY>` — extract table of contents / section outline from a PDF.
- `zotero-cli read --start-page <N> --end-page <M> <ITEM_KEY>` — read specific page ranges of an attached PDF without bloating context.
- `zotero-cli get fulltext <ITEM_KEY>` — retrieve the full indexed text of an item or attachment.
- `zotero-cli annotations list --item-key <ITEM_KEY>` — read user highlights and notes on a paper.
- `zotero-cli related --direction {references,citations,both} <IDENTIFIER>` — query related references/citations for a DOI, arXiv ID, or Zotero `ITEM_KEY`.

**Zotero safety and encoding rules:**
- **Strict Read-Only by default:** Never run mutating commands (`add`, `edit`, `delete`, `attach`, `tags`, `batch`, `duplicates`, `notes create`, `annotations create/update/delete`) without explicit user permission.
- **Windows UTF-8 encoding:** In PowerShell, always prefix `zotero-cli` calls with `$env:PYTHONIOENCODING='utf-8';` when queries or outputs involve Cyrillic or diacritics.

### 2. External federated search and multi-seed graph CLI (`scripts/lit_search.py`)

Run via `uv run .agents/skills/scientific-literature-workflow/scripts/lit_search.py <subcommand>` (use `uv run --script ...` for `pdf-text`):
- `search "<query1>" ["<query2>" ...]` — single or multi-query federated search across OpenAlex, Semantic Scholar, Crossref, arXiv, and OpenAIRE Graph v4 (`--source openaire`, or included in `all` when `OPENAIRE_REFRESH_TOKEN` / `OPENAIRE_API_TOKEN` is configured; plus `--source datacite` for research datasets and CCDC/CSD crystal structures) with `query_overlap` ranking, term filtering (`--require-terms`, `--exclude-terms`, `--author`), and `--compact` mode.
- `paper <ID_OR_CITATION>... [--verify "<expected author/year>"] [--datasets]` — fetch metadata by ID/DOI (including Green OA repository PDF links via OpenAIRE), resolve free-text bibliographic citations, detect DOI typos/collisions, and retrieve linked datasets, software repositories, and CCDC/CSD crystal structures via DataCite and ScholeXplorer v3 (`--datasets`).
- `graph <SEED_DOI_OR_ID>... --mode {prior,derivative,both}` — build co-citation and bibliographic coupling graphs from 1–5 seed papers (OpenAlex + Semantic Scholar with OpenCitations Index v2 fallback), ranking foundational **Prior Works** and recent **Derivative Works** by `seed_overlap` and citation impact.
- `pdf-text <DOI_OR_PDF_URL_OR_PATH> [--pages 1-5] [--query "term"]` — extract page-level text from external papers (**pass the DOI for journal articles**, not a publisher URL without a DOI: OA repository mirrors, Wiley TDM, `PDF_RESOLVER_CMD`, and DOI-keyed caching trigger only when a DOI is present).
- `mp <FORMULA_OR_MP_ID>... [--expect-formula <FORMULA>]` — query the Materials Project Summary API (`MP_API_KEY` in `.env`) for DFT formation enthalpy (eV/atom and kJ/mol f.u.), band gap, $Z$, symmetry, and `energy_above_hull`, with guardrails against migrated legacy `mp-*` IDs (`--expect-formula`). Also enriches `paper 10.17188/*` lookups automatically when `MP_API_KEY` is present.
- `book-search` / `book-get` / `book-read` — optional book discovery, download, and text/outline extraction delegating to a neutral `BOOK_RESOLVER_CMD` CLI hook configured in `.env` or environment variables (no external backend is assumed or required).

All `lit_search.py` commands cache API responses, extracted PDF pages, and OpenAIRE session tokens inside the skill directory (`.agents/skills/scientific-literature-workflow/.lit_search_cache/lit_search/`, overridable via `LIT_SEARCH_CACHE_DIR`; pass `--no-cache` to force refresh). See `references/tools.md` for complete CLI flags and filtering rules.

## Epistemic hierarchy of sources

### 1. Verified full texts (Evidence level)

Full text of an article or monograph read via `zotero-cli` (`read`, `get fulltext`), read from local project files / verified Open Access PDFs, or provided by the user in the session.
- **Permitted:** citing as evidence, extracting numerical parameters, comparing experimental conditions, and evaluating mechanisms.

### 2. Navigational metadata (Triage level)

Titles, authors, venues, citation counts, abstracts, and AI summaries (`TLDR`) returned by `scripts/lit_search.py` or `zotero-cli get metadata`.
- **Permitted:** selecting candidate papers for Stage 2 triage, identifying high-level publication activity, and locating seed DOIs for graph expansion.
- **Prohibited:** citing unread papers as evidence, claiming a hypothesis is confirmed from abstracts/TLDRs alone, or extracting unverified numbers into a manuscript or model.

### 3. Prohibited memory retrieval (Zero unverified reference data)

Never generate citations, DOIs, author lists, or specific reference values (including thermodynamic data, phase transition temperatures, or NIST/JANAF/CRC Handbook constants) from model memory. Every concrete parameter requires verification against a full-text or reference source.

## Protocol stages

### Stage 1: Automated local and external search

1. Select the search route for the goal (see `references/search-strategies.md` if needed).
2. Query the local Zotero library (`zotero-cli search`, including `--qmode everything` and `--mode semantic`).
3. Construct clean keyword queries (3–6 domain terms, **no boolean operators or quotes**) and execute external federated search via `scripts/lit_search.py search`.

### Stage 2: Source triage and full-text resolution

1. Review the records returned by `zotero-cli` and `scripts/lit_search.py`.
2. Cross-check external candidates against local Zotero (`zotero-cli search "<Author Year>"` / `zotero-cli get children <ITEM_KEY>`) to determine which papers already have local PDFs.
3. Present the prioritized triage list:
   - Format every candidate with a **clickable hyperlink** (`[Author et al., year — Title](https://doi.org/...)`).
   - Explicitly mark full-text availability: `[In local Zotero: ITEM_KEY]`, `[Open Access PDF](...)`, or `[External — PDF required from user]`.
   - Explain briefly why each source *may be relevant* based strictly on metadata and abstract.
4. For candidates available in local Zotero, read their full texts via `zotero-cli` (`outline`, `read`, `get fulltext`) to proceed to Stage 3. For candidates missing from local Zotero that have a DOI, invoke `uv run --script scripts/lit_search.py pdf-text <DOI>` (pass the DOI, never a non-DOI publisher URL such as `.../pii/...`) before requesting the PDF from the user; only if `pdf-text <DOI>` returns no PDF, **stop substantive claims** and ask the user to provide the full texts.

### Stage 3: Full-text analysis

Once full text is read (via `zotero-cli` or user-provided PDF):
1. Analyze the methodology, experimental conditions, data tables, figures, and equations.
2. Reference exact sections, page numbers, tables, figures, or equations for every extracted claim.
3. Separate **verified parameters/claims** from **unresolved questions**.
4. Do not modify repository manuscript or code files unless the user's prompt explicitly requested applying the extracted data.
5. Proceed immediately to Stage 4 in the same response.

### Stage 4: Iterative deepening

After analyzing full texts, propose concrete next steps until stopping criteria are met:
- **4.1 Citation chasing (`scripts/lit_search.py graph` / `zotero-cli related`):** take key DOIs cited in the full text and run `lit_search.py graph <DOI>... --mode both` (and check whether high-priority cited works are already in local Zotero).
- **4.2 Re-evaluating Stage 1–2 candidates:** revisit deferred search results whose relevance became clear after reading the full text.
- **4.3 Refined search (`zotero-cli search` + `scripts/lit_search.py search`):** run targeted searches for newly identified intermediate phases, mechanisms, or experimental techniques.

**Stopping criteria:** stop proposing further search iterations only when all data gaps for the task are closed, new queries yield diminishing returns, or the user explicitly commands to stop. When stopping, present a concise status summary (see `references/output-formats.md`).
