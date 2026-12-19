# Open Tasks

One line per task, newest on top: date, status, who asked. An entry is removed when the task is implemented, entered in [FEATURES.md](FEATURES.md), tested green and entered in [TESTS.md](TESTS.md).

## Maintainer orders

## Family

- 2026-12-13, open, development/coder/ai, machine-queue priority 1: split the CI `build` job, measured at 40.7–50.5 minutes in the last successful push runs, below 15 minutes (move tests into `test-jobs` of scratch's docker-image.yml or split the build), so scratch can set `timeout-minutes: 20` on the build job.
- 2026-11-30, open, review of 1.0.1: an image `mwaeckerlin/tika` of the family, built from Apache Tika with Tesseract on the family's bases, to replace the foreign `apache/tika:latest-full` in docker-compose.yml, see README «OCR» and CONTRIBUTING.
