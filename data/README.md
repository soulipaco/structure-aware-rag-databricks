# Public demo data

The public demo uses a point-in-time subset of Title 21 of the U.S. Electronic
Code of Federal Regulations: Parts 11, 210, and 211, all dated 2026-07-31.
The source owner is the Office of the Federal Register / U.S. Government
Publishing Office.

This is an independent portfolio project. It is not an official edition of the
CFR, is not affiliated with or endorsed by OFR/GPO, and does not provide legal
advice. Agency seals and official logos are not included.

The repository commits the versioned manifest and a minimal test fixture, not
the complete source responses. Downloaded XML is written under `data/raw/`,
which remains ignored by Git.

From the repository root:

```bash
python scripts/acquire_ecfr_demo.py --check
python scripts/acquire_ecfr_demo.py
```

Both modes validate the expected title and part, XML structure, response type,
common corpus date, and SHA-256. `--check` performs no writes. The acquisition
command never falls back to the continuously changing `current` endpoint.

Official references:

- [eCFR API documentation](https://www.ecfr.gov/developers/documentation/api/v1)
- [CFR XML user guide and downstream-use guidance](https://www.govinfo.gov/bulkdata/CFR/resources/CFR-XML_User-Guide_v1.pdf)
- [About the eCFR and its legal status](https://www.archives.gov/federal-register/cfr/about-ecfr)

Every downloaded file retains its immutable acquisition URL, point-in-time
date, and expected digest in `data/manifests/ecfr_title21_demo.json`.
