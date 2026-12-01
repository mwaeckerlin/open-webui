# Contributing

Conventions of this repository where it departs from the rules of the mwaeckerlin images.

## Foreign images

The images of the family build on `mwaeckerlin/…` bases, and a foreign image runs only in the tests. [docker-compose.yml](docker-compose.yml) runs one foreign image in production: `apache/tika:latest-full` in the optional profile `tika`, for the text in the images of PDF documents (README, «OCR»). No `mwaeckerlin/tika` exists; Apache publishes Tika with Tesseract for amd64 and arm64, and the stack starts it only on request, without capabilities, without new privileges, as an unprivileged user and without a published port. An image of the family for Tika is an open task in [TODO.md](TODO.md); once it exists, it replaces `apache/tika:latest-full`.

## Security workarounds

A package the build raises above upstream's version, or a published advisory the image keeps, carries a `SECURITY-WORKAROUND:` marker in [security-overrides.in](security-overrides.in) and a line in the register of [README.md](README.md), «Security Workarounds». `tests/docs-contract.sh` turns red when a review date has passed, and `tests/audit.py` when the image holds an advisory no marker names. A new Python pin goes into `security-overrides.in`; `npm run lock:security` then writes it with its hashes into `security-overrides.txt`. An archive from outside a registry goes into `security-downloads.txt` with an address that names its version and its SHA-512.
