# Open Tasks

One line per task, newest on top: date, status, who asked. An entry is removed when the task is implemented, entered in [FEATURES.md](FEATURES.md), tested green and entered in [TESTS.md](TESTS.md).

## Maintainer orders
- 2026-12-19, open, development/coder/ai, for 1.0.18 after 1.0.17 is pushed: upstream 0.14.3 `routers/channels.py:2388` lets a webhook post only while its creator is still a manager of the channel, but skips that check for `creator.role == 'admin'`; the route `/api/v1/channels/webhooks/{id}/{token}` takes no account, so the guard keeps the role `admin` and an administrator removed as manager of a channel of bob still posts through his webhook. With the homes the creator is read as a user of the role `user`; e2e case «a webhook of the administrator removed as manager posts nothing», npnp, docs.

## Family

- 2026-12-13, open, development/coder/ai, machine-queue priority 1: split the CI `build` job, measured at 40.7–50.5 minutes in the last successful push runs, below 15 minutes (move tests into `test-jobs` of scratch's docker-image.yml or split the build), so scratch can set `timeout-minutes: 20` on the build job.
- 2026-11-30, open, review of 1.0.1: an image `mwaeckerlin/tika` of the family, built from Apache Tika with Tesseract on the family's bases, to replace the foreign `apache/tika:latest-full` in docker-compose.yml, see README «OCR» and CONTRIBUTING.
