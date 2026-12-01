# Synthetic local formulary (`formulary.csv`)

**SYNTHETIC / UNVERIFIED. Not a clinical reference. Never shown to patients.**

- Holds 172 commonly used medicines in Pakistan. Each entry has:
  - the generic name and an Urdu-script spelling
  - common brand names with Urdu-script spellings
  - drug class, form, strengths and route
- Compiled from general knowledge for this project (ADR 0011). **Nothing has been checked against
  DRAP registrations, package inserts or a pharmacist.** Any brand–generic mapping, strength or
  spelling may be wrong or out of date. Brand names are trademarks of their owners.
- **Brands:** 26 entries have none listed, where we weren't confident about a local brand.
- **Urdu spellings** are phonetic transliterations, written for this project. They aren't
  reviewed.
- **Uses:**
  - drug-name correction candidates for ASR (Phase 9, H08-C2: matches are suggestions, low
    confidence shows "unrecognised medicine")
  - output-guard and dose-detector vocabulary (Phase 5, H03-C5)
  - synthetic prescriptions in the population generator
- **Loading.** The loader puts the file into `clinic.formulary` with
  `provenance = 'synthetic_unverified'`. A CHECK constraint allows no other value.
- **Format.** CSV, UTF-8. Lists are `;`-separated, and `brand_names` aligns with
  `brand_names_ur`. The ids (`F001…`) are stable; append new entries at the end.
