# Temporary Python dependency security exception

## Pillow CVE-2026-137940 / GHSA-rr9w-vmjp-9cg9

- Accepted: 2026-12-27; expires: 2027-01-31 (UTC).
- Scope: the Pillow **13.0.0** finding only, while the vulnerability database reports no fixed release.
- Advisory: https://github.com/advisories/GHSA-rr9w-vmjp-9cg9
- Risk: certain signed-integer ImageMath divide/modulo operations can crash an application.
- Rationale: the web service uses Pillow for image validation, cropping and OCR; the application and its installed Python dependencies have no references to the affected API. The website restricts uploaded files by their actual signature and explicitly selects the decoder, rejects integer/float image modes, limits dimensions, and passes validated image objects to RapidOCR. Existing malware scanning and upload byte limits remain in force.
- Residual risk: a source-reference check is not a proof against dynamic calls or other vulnerabilities. Other security findings remain blocking; the scheduled audit reports this advisory even when the temporary exception applies.
- Exit: the daily audit fails the exception if affected API references are introduced, a patch is reported, the installed version differs, or the expiry is passed. The web dependency range already permits Pillow 13.1.0 and later 13.x releases, and daily Dependabot checks remain enabled. Once the patched release is available, raise the minimum to the fixed version, remove this exception, run the scanner tests, and rebuild the web service to apply the update.
