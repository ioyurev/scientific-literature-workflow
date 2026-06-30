# Literature search tools

Load this file when you need to choose a search tool or formulate queries
for a specific database.

## Comparison table

| Tool | Primary function | When to use | Key limitations | Free access |
|------|-----------------|-------------|-----------------|-------------|
| **Google Scholar** | Universal search across all disciplines | Keyword search, standards, grey literature | No AI analysis, no API | Full |
| **Google Scholar Labs** | AI search with research questions | Multi-faceted research questions | Limited access (waitlist), English only | Limited |
| **Consensus** | Consensus checking, automated reviews | "Does X help with Y?" questions, Deep Search for reviews | Quick unlimited; Pro/Deep limited (3/month Free) | Freemium |
| **Semantic Scholar** | Semantic search + citation analysis | Highly Influential Citations, Research Feeds, monitoring | TLDR only for CS/biomedicine | Full |
| **ResearchRabbit** | Citation graph exploration | Expanding from 1–3 seed articles, visualization | Requires seed articles, up to 50 seed/search Free | Freemium |
| **OpenAlex** | Programmable database with API | Bibliometric analysis, bulk downloads | Requires programming, 100k credits/day limit | Freemium (API) |
| **Elicit** | AI assistant for literature reviews | Data extraction from articles, tables, Research Reports | 2 Reports/month, 4 PDFs in Paper Chat on Basic | Freemium |
| **SciSpace** | AI for reading and analyzing PDFs | Chat with PDF, explaining complex fragments | 100 credits/month on Free | Freemium |
| **Perplexity AI** | Web search with AI summarization | Quick answers with citations, current information | 5 Pro/Deep Research per day on Free | Freemium |
| **Connected Papers** | Citation-based relationship visualization | Graph navigation from 1 seed article, Prior/Derivative Works | 5 graphs/month on Free | Freemium |

## Decision tree: choosing a tool

```text
I have a specific article and want to:
├─ Find similar works → ResearchRabbit / Connected Papers
├─ Understand how it's cited (support/criticism) → Semantic Scholar
└─ Ask questions about the text → SciSpace / Elicit Paper Chat

I have no articles, I want to find literature on a topic:
├─ Simple keyword search → Google Scholar
├─ Research question (multi-faceted) → Scholar Labs / Consensus
├─ Semantic search (understands synonyms) → Semantic Scholar / Perplexity
└─ Check consensus ("does X help with Y?") → Consensus

I need an automated review/table:
├─ Literature review (auto-generation) → Consensus Deep Search / Elicit Report
├─ Table with extracted data → Elicit (Custom Columns)
└─ Bibliometric analysis → OpenAlex API

I need monitoring of new publications:
├─ By topic → Semantic Scholar Research Feeds / Google Scholar Alerts
├─ By author → Semantic Scholar Author Alerts / ResearchRabbit
└─ By key article (new citations) → Semantic Scholar
```

## Quick-start checklist

| # | Question | If yes → tool |
|---|----------|--------------|
| 1 | User has a specific article? | ResearchRabbit / Connected Papers |
| 2 | Simple keyword search? | Google Scholar |
| 3 | Consensus check ("does X help with Y?")? | Consensus |
| 4 | Automated review (Deep Search)? | Consensus / Elicit |
| 5 | Table with extracted data? | Elicit |
| 6 | Citation analysis (support/criticism)? | Semantic Scholar |
| 7 | Monitoring new publications? | Semantic Scholar / Google Scholar Alerts |
| 8 | Bibliometric analysis? | OpenAlex |
| 9 | Graph visualization? | ResearchRabbit / Connected Papers |
| 10 | User can code? | OpenAlex (otherwise — web tools) |

## Query format by tool

| Tool | Query format | Example |
|------|-------------|---------|
| Google Scholar | Keywords (no quotes, no `author:`) | `CALPHAD rare earth thermodynamic modeling` |
| Scholar Labs | Full research question | `How does temperature influence phase stability in oxide ceramics?` |
| Consensus | Yes/no or research question | `Does annealing improve phase purity in oxide ceramics?` |
| Semantic Scholar | Conceptual or with operators | `How do grain boundaries affect ionic conductivity?` |
| ResearchRabbit | DOI/title of 1–3 seed articles | `10.1016/j.example.2023.12345` |
| OpenAlex | API query with filters | `?filter=publication_year:2020-2025,is_oa:true&search=oxide ceramics` |
| Elicit | Research question (PICO-style) | `What synthesis methods achieve highest phase purity in oxide ceramics? Studies 2015–2025` |

## Formatting clickable search URLs

**Google Scholar:**
```
🔍 [your query description](https://scholar.google.com/scholar?q=keyword1+keyword2+keyword3)
```
Replace spaces with `+`.

**Semantic Scholar:**
```
🔍 [your query description](https://www.semanticscholar.org/search?q=keyword1%20keyword2%20keyword3)
```
URL-encode special characters: spaces → `%20`.

**Other tools** (Elicit, Consensus, ResearchRabbit): specify the interface/mode
and provide the query as a copyable code block.

## Tool-specific notes

### Google Scholar
- Do not use quotes (Scholar searches all words by default).
- Do not use `author:` (misses name variants).
- 3–6 keywords is optimal.
- Check first 5–10 pages of results, not just the first.

### Semantic Scholar
- TLDR available for CS and biomedicine only.
- Citation classification: Cites Methods / Results / Background.
- Highly Influential Citations filter for finding methodologically
  significant works.
- Filters: Field of Study, Year, Open Access.

### Elicit — interfaces

Always specify which Elicit interface to use:

1. **Find Papers** — search and create tables with extracted data.
2. **Research Agent** — deep research question with automatic synthesis.
3. **Report (Workflow)** — automated review (limited per month).

### Consensus
- Quick Search: unlimited (analyzes up to 10 articles).
- Deep Search: limited (3/month on Free).
- Consensus Meter shows Yes/No/Possibly distribution — a trend indicator,
  not evidence.

### ResearchRabbit
- Does not work without seed articles.
- Iterative refinement: add seeds → graph recalculates.
- Prior Works = foundational; Derivative Works = recent.

### Connected Papers
- 5 graphs/month on Free.
- Input: DOI or exact title of 1 article.
- Does not understand keywords — only specific articles.

### OpenAlex
- Requires programming skills (Python/R).
- CC0 license — can be used in commercial projects.
- Filters: countries, institutions, Open Access, citation count.
