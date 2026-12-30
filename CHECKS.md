# Archive checks for PDMGuard 1.13.0, revision r18

VERSIONICS-2026-0003 · 30 December 2026 · Linux x86-64 · CPython 3.12.16

## What was tested

| Test target | Outcome |
| --- | --- |
| Archived source package | 335 core tests passed |
| Original installed wheel | 335 core tests passed |
| Installed VERSIONICS wheel | 335 core tests passed |
| Original r18 release checks in an isolated copy | 55 passed normally and 55 passed with Python -O |
| Deterministic example | All three runs reproduced the same 120 decisions and the same five output files |

The counts refer to repeated runs of the same suites. The 55 checks cover the original packaging and release procedures. This public archive includes the core tests and omits the internal release workflow. The tests establish local consistency only. No remote CI, cross-platform testing, external model validation or equipment deployment was performed here.

## Reproduction

The synthetic input uses the default 120 assets, 40 cycles and fleet seed 7. The run uses P4V2 with the template adapter and narrative seed 0. Use the [quick start](README.md) to replay the example.

| Identifier | Expected value |
| --- | --- |
| Core source SHA-256 | `9f3758067b217e2785413411874018474980dc532a1d5e554e4f641c8e22d2da` |
| Example run ID | `fefc431c2bb9146cf5c57440e328bcdc7695bf5a6ccdc8ac02ccca463408be60` |

The curated source archive retains all 20 core modules, 16 test package files and two examples. All 38 Python files match the supplied source and original wheel byte for byte. The MIT notice is unchanged. VERSIONICS supplied current citation metadata, a concise README, three technical guides from the distribution and the installation package with build tag `1versionicsr18`. This build uses setuptools 84.2.1 and wheel 0.48.0. The original build specified setuptools 84.0.0.

To check the downloaded VERSIONICS source ZIP, wheel and fleet JSON, place them in the same folder as `SHA256SUMS.txt` and run `sha256sum -c SHA256SUMS.txt`. GitHub also generates two separate source archives for the tag.
