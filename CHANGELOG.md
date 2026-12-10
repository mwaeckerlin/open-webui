- 2026-12-10 **1.0.16**
    - The frontend build takes dompurify 3.5.0 or later, which fixes the advisories GHSA-qm7q-q8h9-jg8q and GHSA-hrxw-jjj6-2g2j, published on 2026-12-03, in dompurify 3.4.17; since then the dependency audit stopped every build of 1.0.15
    - The frontend build takes @rollup/plugin-commonjs 28.0.0 or later, which needs no glob, so the dependencies of the frontend no longer carry glob 8.1.0 with the advisory GHSA-c6wh-w8c3-cv3g, published on 2026-12-04; glob fixes it only in 14.0.6 and publishes no fixed glob 8
    - The upgrade step that embeds every document anew through LiteLLM takes no e-mail address any more: it runs as the oldest active administrator and names that account in its output. A command that still passes an address stops and says to remove it. Without any account and without any stored file, memory or knowledge base it reports that there is nothing to embed; without an active administrator it stops and names the cause and what the operator can do
    - The image build no longer stops at the list of left-out packages: upstream's lock does not list numba any more, so it is removed from `LEFT_OUT_PACKAGES`
    - The image builds with Open WebUI 0.14.0 again: EPUB, OpenDocument Text and Outlook messages are still read, because that release reads them with its own readers. filelock stays at the fixed 4.3.2

- 2026-12-02 **1.0.15**
    - Version 1.0.14 was not published, because the dependency audit of its run found the advisory GHSA-25mm-r35j-6hgm, published on 2026-12-01, in tar 7.5.22 of the frontend build. The build takes tar 8.0.0 or later, the version that fixes it; the image of 1.0.15 carries the changes of 1.0.14

- 2026-12-01 **1.0.14**
    - The frontend build takes cross-spawn and ws at the fixed version or later (`>=7.1.0`, `>=8.23.0`) instead of exactly those versions, so newer releases are used and the advisory floor stays

- 2026-12-01 **1.0.13**
    - The frontend build takes ws 8.23.0, which fixes GHSA-37g9-w4hg-h9qr (memory exhaustion by unbounded automatic pong responses), published on 2026-12-01 and found in ws 8.21.0 by the scheduled dependency audit of 1.0.12

- 2026-12-01 **1.0.12**
    - Version 1.0.11 was not published, because its dependency audit found the advisory GHSA-ghv9-86vm-4v8m, published on 2026-12-01, in cross-spawn 7.0.6 of the frontend build. The build takes cross-spawn 7.1.0, the version that fixes it; the image of 1.0.12 carries the changes of 1.0.11

- 2026-12-01 **1.0.11**
    - The upgrade manual explains partial reindex failures, recovery and the limit of the knowledge-vector completeness check.
    - Test stacks and image checks use checkout-specific ownership and a shared lock. Cleanup preserves foreign resources. A cleanup failure makes a successful run fail and retains an earlier failure status. Current-image checks use the private build `open-webui-test:<owner>`; upgrade and reference checks retain the released image. The production build keeps its existing tags, and test helpers run unprivileged.
    - The runner checks source fingerprints before building, before image-dependent groups and after execution. Failed producers cannot pass image or audit checks by printing the expected output; absence probes require Docker status `127`.
    - Audit cleanup waits for an admitted build, removes invocation-labelled containers by full ID, confirms their removal and removes its private frontend image while retaining the lock and original failure or interruption status. Repeated signals do not interrupt cleanup.
    - The audit rejects incomplete npm reports, unresolved advisory references and inconsistent vulnerability counts. OSV queries follow every page with its distribution; `AUDIT_OSV_MAX_PAGES` sets a positive per-query request limit, 1000 by default, and pending pages at that limit fail the audit.

- 2026-12-01 **1.0.10**
    - Versions 1.0.8 and 1.0.9 were not published, because their test run failed: upstream's update of a file re-adds it to every knowledge base that holds it, so the test that refused the embeddings of a document did not leave its knowledge base without vectors, and `start.py --reindex` exited 0 as it should. The test now has a knowledge base that the knowledge search cannot embed. The image of 1.0.10 carries the changes of 1.0.8

- 2026-12-01 **1.0.9**
    - Test only: the refusal of the embeddings of a document of a knowledge base lasts until the knowledge search embeds the knowledge base

- 2026-12-01 **1.0.8**
    - The upgrade step `start.py --reindex` exits 1 and names the cause when «Reindex» of Open WebUI answers true but did not finish: when the knowledge search holds fewer knowledge bases than exist, and when the collection of a knowledge base lacks the vectors of its files with text

- 2026-12-01 **1.0.7**
    - A push never cancels a run that a person started by hand

- 2026-12-01 **1.0.6**
    - A push cancels the running pipeline of an earlier commit of the same branch

- 2026-12-01 **1.0.5**
    - The README explains chat, document questions and speech input, with native screenshots from the isolated browser tests and separate administration and development sections.

- 2026-11-30 **1.0.4**
    - The upgrade step `start.py --reindex <e-mail of an administrator>` works with every sign-in mode: a deployment that signs in through OpenID Connect alone, with the password sign-in and the login form switched off and no trusted header, can run it now, and it still refuses an unknown address and a user who is no administrator

- 2026-11-30 **1.0.3**
    - Version 1.0.2 was not published, because its test run on amd64 failed: the speech sample was transcribed as «asked not what your country can do for you», and the test accepted only «ask not». The test accepts both spellings; the image of 1.0.3 carries the changes of 1.0.2 (arm64 build, filelock 4.3.2 with unstructured 0.27.38, no chromadb server)

- 2026-11-30 **1.0.2**
    - The image builds for arm64 again: the packages that compile from source no longer receive a compiler option of clang that Alpine's compiler refuses
    - The image carries filelock 4.3.2 with unstructured 0.27.38, which closes the 13 published filelock advisories; documents read as before
    - The image leaves out the HTTP server of the vector database chromadb and its role authorization, which Open WebUI never starts; the 4 chromadb advisories, which have no fixed release, concern only that server

- 2026-11-30 **1.0.1**
    - LiteLLM embeds the documents and transcribes the speech input, with the embedding model `text-embedding-3-small` and the speech model `whisper-1` unless the operator names others; the image carries no local model and no PyTorch any more and shrinks from 3.78GB to 1.87GB
    - The image runs on Alpine and musl without a shell, with the same user and group numbers as before
    - Upgrade: the knowledge bases, the memories and the files attached to chats of version 1.0.0 are found again once the operator runs `start.py --reindex` with the e-mail address of an administrator in the container, which embeds all of them anew through LiteLLM
    - Removed with the local models: the build arguments `RAG_EMBEDDING_MODEL`, `AUXILIARY_EMBEDDING_MODEL` and `WHISPER_MODEL`, and the variables `AUXILIARY_EMBEDDING_MODEL`, `WHISPER_MODEL` and `WHISPER_MODEL_DIR`; `RAG_EMBEDDING_MODEL` names the embedding model of LiteLLM. A setting that cannot work any more stops the start with a message that names it and what to set instead; a setting without effect gives a warning
    - Left out with the local models: the local engines of the admin panel and reranking with a local model
    - The leaderboard of the models lists the ratings without weighting them by topic, also for a search by topic
    - The text in the images of scanned PDF documents is read by the optional Apache Tika with Tesseract, which the stack starts on request
    - Packages with published vulnerabilities are raised to their fixed versions, in the backend and in the frontend, each pinned with its hashes or its SHA-512; the tests audit the packages of the image and accept only the documented advisories
    - A missing embedding or speech model, and a LiteLLM that does not answer, end in a message on the page

- 2026-11-27 **1.0.0**
    - Open WebUI from its latest release, with LiteLLM as the only model backend, as one container without shell or package manager, running as an unprivileged user without capabilities, with all its state in one volume
    - Users sign in through the e-mail and name headers of Authentik and get the role `user` without waiting for an administrator; they see a model once an administrator granted it, or every model when the operator switches the access control of the models off
    - The sign-up with a password stays closed
    - The key of LiteLLM comes as a Docker secret: the container configuration and the stack show only its path, the database never holds it, and a changed key or address takes effect at the next start
    - The sessions survive a new container
    - The models are part of the image, so the service starts and chats without internet access and sends no telemetry
    - Published for amd64 and arm64 under one tag, built, tested and published automatically on every change and after every new release of Open WebUI
