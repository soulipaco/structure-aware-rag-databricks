# Public corpus selection

## Recommendation

**Primary corpus: a point-in-time subset of the U.S. Electronic Code of Federal Regulations—21 CFR Parts 11, 210, and 211.**

Use the official eCFR Versioner API to retrieve each part as XML for a single pinned date. This is the best demonstration because the corpus is small but structurally rich, uses stable legal citations, contains nested part/subpart/section/paragraph hierarchy, and includes real intra- and cross-part references. Government reuse guidance is unusually clear: the official CFR XML guide states that U.S. Government works are not subject to copyright and that OFR/GPO do not restrict downstream use of CFR data, while warning re-publishers not to represent themselves as the official source.

**Fallback corpus: a commit-pinned subset of the Kubernetes documentation repository.** It is already Markdown, has dense hyperlinks and hierarchy, is versionable by Git commit, is available in many languages, and is explicitly licensed CC BY 4.0. It provides the fastest route to a working public demo if XML extraction is deferred, though it is a less distinctive evidence/relationship challenge.

This is a technical corpus selection, not legal advice. Rights must be rechecked at acquisition time and recorded in the manifest.

## Criteria derived from the implementation

The current code works best when each source can provide:

- stable document and section identifiers for `source_id`, `document_id`, `heading_path`, and citations;
- explicit hierarchy that can be preserved without inventing parentage;
- text references that can be resolved conservatively into document/section edges;
- source-observed prose that remains separate from generated `retrieval_text`, summaries, questions, and scenarios;
- manageable individual files that fit incremental hashing, extractor-version state, and a reviewer-sized demo;
- content in Markdown, delimited, or JSON formats—or a format whose parser is valuable enough to implement next;
- stable version pins and an authoritative rights statement suitable for a source manifest;
- answerable and deliberately unanswerable questions that exercise evidence rate and abstention;
- enough semantic and structural ambiguity to compare vector retrieval, hierarchy expansion, and reference-aware retrieval.

## Candidate comparison

| Candidate | Source owner and demo story | Format, size, hierarchy, relationships | Acquisition, stability, languages | Reuse and Git treatment | Fit and portfolio trade-offs |
|---|---|---|---|---|
| **eCFR: 21 CFR Parts 11, 210, 211** | Office of the Federal Register/GPO; “evidence-aware retrieval across electronic records and pharmaceutical manufacturing rules.” | Three XML documents; roughly dozens of sections and low-single-digit MB or less. Title → chapter → subchapter → part → subpart → section → paragraph. Exact CFR citations create strong intra- and cross-part edges. | No-login Versioner API; pin a date and part query. eCFR is continuously updated and identifies its “up to date as of” date. English only for the authoritative source. | CFR government text is generally unrestricted for reuse; do not imply official status or use protected seals/logos. Raw XML may legally be committed, but a manifest + deterministic download is cleaner and prevents stale duplication. | **Best overall.** Excellent hierarchy, citation IDs, cross-references, provenance, missing-evidence cases, and multi-hop evaluation. Requires a new XML extractor and careful “authoritative but unofficial” disclaimer. |
| **Kubernetes documentation subset** | Kubernetes/CNCF community; “navigate operational concepts and linked procedures across versioned product docs.” | Markdown with YAML front matter; choose 8–15 related concept/task pages, normally hundreds of KB. Directory/page headings plus dense internal links. | Pin a `kubernetes/website` commit or release branch; fetch raw files from GitHub. Many official localization trees exist. | Repository license is CC BY 4.0: retain attribution, license notice, source URI, and modification notice. Selected raw files can be committed if attribution is preserved; manifest download is still preferable. | **Best fallback.** Works with the current Markdown extractor and is easy to reproduce. Strong vector/link demo, but less unusual and less structurally demanding than regulations. Hugo shortcodes/front matter need normalization. |
| **NIST CSF 2.0 family** | NIST; “connect the CSF Core, Implementation Examples, and Quick Start Guides.” | Core PDF, supplemental spreadsheet/JSON resources, and several related PDF guides. Function → category → subcategory hierarchy and informative-reference mappings. A small set is a few MB. | Official CSRC/NIST download pages with publication identifiers, dates, DOIs, and translations for selected guides. | NIST says unmarked information is public information that may be copied/distributed and requests appropriate credits; individual items and third-party material must be checked. Prefer manifest download until each file’s notice is verified. | Strong business/security story and evidence-conditioned metadata. Mixed PDF/XLSX/JSON makes parsing work substantial; some mappings may incorporate third-party rights. Cross-document edges are curated but less uniform than CFR citations. |
| **EUR-Lex legal-act cluster** | Publications Office of the EU; e.g. AI Act plus referenced/amended acts. | HTML, PDF, Formex XML, RDF metadata. Articles/chapters/annexes and very rich legal relationships. A 3–5 act subset is manageable but individual acts can be long. | Stable CELEX/ELI identifiers; Cellar REST and SPARQL support content/metadata relationships. EUR-Lex web-service search requires registration, while direct document URLs/Cellar access support retrieval. Broad multilingual coverage. | EUR-Lex says data may be reused free of charge subject to copyright conditions; Commission-owned web content is generally CC BY 4.0 unless stated otherwise. Third-party elements, trademarks, and document-specific notices require review. Use a manifest and avoid committing raw files until each notice is recorded. | Outstanding multilingual and graph-retrieval potential, but rights and acquisition are more nuanced, XML is more complex, and the corpus can overwhelm a small first demo. |

## Official sources and rights links

### Primary: eCFR

- [eCFR developer API documentation](https://www.ecfr.gov/developers/documentation/api/v1)
- [21 CFR Part 11 — Electronic Records; Electronic Signatures](https://www.ecfr.gov/current/title-21/chapter-I/subchapter-A/part-11)
- [21 CFR Part 210 — Current Good Manufacturing Practice](https://www.ecfr.gov/current/title-21/chapter-I/subchapter-C/part-210)
- [21 CFR Part 211 — Current Good Manufacturing Practice for Finished Pharmaceuticals](https://www.ecfr.gov/current/title-21/chapter-I/subchapter-C/part-211)
- [GovInfo developer and bulk-data resources](https://www.govinfo.gov/developers)
- [Official CFR XML user guide, including downstream-use guidance](https://www.govinfo.gov/bulkdata/CFR/resources/CFR-XML_User-Guide_v1.pdf)
- [National Archives explanation of eCFR status](https://www.archives.gov/federal-register/cfr/about-ecfr)

### Alternatives

- [Kubernetes documentation repository](https://github.com/kubernetes/website) and [CC BY 4.0 license](https://raw.githubusercontent.com/kubernetes/website/main/LICENSE)
- [Kubernetes release/version policy](https://kubernetes.io/releases/)
- [NIST CSF 2.0 final publication](https://csrc.nist.gov/pubs/cswp/29/the-nist-cybersecurity-framework-csf-20/final) and [CSF 2.0 Quick Start Guides](https://www.nist.gov/cyberframework/quick-start-guides)
- [NIST copyrights and disclaimers](https://www.nist.gov/copyrights-disclaimers)
- [EUR-Lex reuse options and data model](https://eur-lex.europa.eu/content/help/data-reuse/reuse-contents-eurlex-details.html?locale=en)
- [European Commission legal notice and CC BY 4.0 reuse policy](https://commission.europa.eu/legal-notice_en)
- [EUR-Lex Artificial Intelligence Act, CELEX 32024R1689](https://eur-lex.europa.eu/legal-content/EN/TXT/?uri=celex%3A32024R1689)

## Smallest useful initial subset

Pin all three API responses to the **same available point-in-time date**; the implementation plan uses `2026-07-31`, which the official Part 211 page identifies as its current “up to date as of” date during this review. If the Versioner endpoint rejects that date for another part, the acquisition script must fail and require a newly verified common date rather than silently use “current.”

1. `21 CFR Part 11 — Electronic Records; Electronic Signatures`
2. `21 CFR Part 210 — Current Good Manufacturing Practice in Manufacturing, Processing, Packing, or Holding of Drugs; General`
3. `21 CFR Part 211 — Current Good Manufacturing Practice for Finished Pharmaceuticals`

This subset is intentionally small. Part 211 has substantial internal hierarchy and citations; §211.3 explicitly imports definitions from §210.3, giving a clean cross-document edge; Part 11 adds a related but separately scoped electronic-records document and strong insufficient-evidence tests. Additional referenced parts should remain unresolved/out-of-corpus in the first demo so abstention and boundary behavior are visible.

## Why this corpus demonstrates the architecture best

- **Structure is authoritative, not inferred.** XML nodes and CFR labels provide evidence for parents, children, ordering, and IDs.
- **Chunking has a real failure mode.** A paragraph can depend on its section heading, subpart, earlier definition, or a cited section; flat chunks lose that context.
- **References are explicit.** Citations such as `§ 210.3` or `§§ 211.180 and 211.182` can become typed edges with exact evidence spans.
- **Vector and hierarchy answer different questions.** Semantic search finds the relevant rule; hierarchy restores scope and surrounding qualifications; reference traversal follows imported definitions or obligations.
- **Evidence-conditioned metadata is natural.** Authority, source notes, amendment notes, and citations exist only on particular nodes. The parser can leave absent fields null rather than generate them.
- **Stable provenance is straightforward.** Each chunk can cite title, part, section/paragraph label, point-in-time date, source URL, and raw-file hash.
- **Abstention is testable.** Referenced regulations outside the three-part boundary remain deliberately unavailable and should not be improvised.
- **The story is distinctive but manageable.** Three small related regulations are more credible than a toy FAQ and easier to review than an entire legal code.

## Proposed demo questions

These are question designs, not claimed benchmark results. Exact expected spans must be authored only after the pinned XML is parsed.

| Type | Proposed question | Expected retrieval behavior |
|---|---|---|
| Single-document factual | “What records must be maintained for routine calibration checks of automatic or electronic equipment under §211.68(a)?” | Retrieve the exact §211.68 paragraph and cite its stable section/paragraph ID. |
| Parent-context | “Under Part 211, which broader equipment subpart contains the controls for automatic, mechanical, and electronic equipment?” | A leaf hit should be expanded to its `Subpart D—Equipment` parent without treating the parent text as the leaf citation. |
| One-hop cross-reference | “Which definitions apply to Part 211, and where are they defined?” | Retrieve §211.3, resolve its citation to §210.3, and return both evidence nodes with separate citations. |
| One-hop intra-document | “Which record sections does §211.67(c) require for equipment cleaning and maintenance?” | Retrieve §211.67(c), then follow its citations to §§211.180 and 211.182 within Part 211. |
| Multi-hop | “For an equipment-cleaning record referenced by §211.67(c), what general record-retention rule applies?” | Traverse §211.67(c) → §211.180/§211.182 and select the precise retention evidence. The gold set must name the exact path and evidence after parsing. |
| Intentionally missing | “What is the required retention period for a record governed only by a CFR part outside Parts 11, 210, and 211?” | State that the corpus is insufficient; do not infer from a nearby Part 211 rule. |
| Insufficient relationship evidence | “Does Part 11 automatically supersede every paper-record requirement in Part 211?” | Return relevant scope evidence if present, but abstain from a categorical legal conclusion unless the selected text directly supports it. |

## Legal and attribution requirements

- Preserve the source owner (`Office of the Federal Register / U.S. Government Publishing Office`), title/part, point-in-time date, source URL, acquisition timestamp, and SHA-256 for each raw response.
- State that the demo is an independent portfolio project and is **not an official edition or legal advice**. Do not use agency seals, CFR logos, or wording that implies OFR/GPO sponsorship.
- Keep the source text unmodified in the raw layer. Record normalization as a derived artifact with code version and raw hash.
- Recheck the official reuse guidance and each response at acquisition time. If third-party material or a separate notice appears, exclude it or document the applicable terms.
- For Kubernetes fallback, comply with CC BY 4.0 attribution, license-link, source-link, and change-indication requirements.
- For NIST/EU candidates, verify item-specific notices and third-party content before redistribution; the general website policy is not a substitute for the document’s own notice.

## Commit, download, or manifest?

**Recommendation: commit the acquisition script, manifest schema, pinned manifest, attribution file, and gold questions; download raw eCFR XML on demand into ignored `data/raw/`.**

Although CFR text is generally reusable and could be committed, manifest-driven download is preferable because it keeps the repository small, preserves provenance, makes version drift visible, and prevents a stale raw copy from appearing official. The script must use immutable date-specific URLs, validate content type and expected root/part identifiers, calculate hashes, and stop on mismatch. Do not fall back to unpinned `current` content.

A tiny normalized fixture containing only the minimum sections needed for unit tests may be committed if it includes source/date/rights metadata and is generated reproducibly from the pinned raw files.

## Risks and mitigations

| Risk | Mitigation |
|---|---|
| eCFR is authoritative but unofficial and changes continuously. | Pin one common date, display it in every citation, link the official source, and add a non-legal-advice/non-official disclaimer. |
| API throttling or anti-scraping controls affect reproduction. | Fetch only three part endpoints, use a descriptive user agent, cache by hash, avoid parallel scraping, and provide GovInfo annual-edition fallback instructions. |
| The current extractor registry has no XML parser. | Make the XML extractor the first implementation task; validate hierarchy/citations against hand-checked sections. |
| Citation parsing creates false edges. | Accept only CFR citation grammar with title/part/section context; retain the observed citation text and leave ambiguous targets unresolved. |
| Multi-hop retrieval drifts into legal interpretation. | Evaluate retrieval paths and evidence spans, not legal conclusions; require explicit citations and abstain when scope is insufficient. |
| The three-part corpus is too easy for semantic search. | Include parent-dependent, definition-import, citation-following, and missing-part questions; compare flat/vector-only and expanded paths. |
| Committing normalized derivatives obscures changes. | Store raw hash, normalizer version, generated timestamp, and a regeneration command in every manifest entry. |
