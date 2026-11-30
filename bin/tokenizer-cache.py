#!/usr/bin/env python3
"""Lay out the checked files of a Hugging Face model as the cache of the Hub.

    tokenizer-cache.py DOWNLOADS MODEL CACHE

DOWNLOADS holds the files the build downloaded from security-downloads.txt
and checked against their SHA-256, as <model>/resolve/<revision>/<file>
below huggingface.co. The files of MODEL at its one revision become
CACHE/models--<org>--<name>/snapshots/<revision>/<file>, and refs/main names
the revision, so the libraries load the model from CACHE without network.
A model without files, or with files of more than one revision, stops the
build and names what security-downloads.txt needs.
"""
import os
import shutil
import sys


def lay_out(downloads, model, cache):
    resolved = os.path.join(downloads, model, "resolve")
    revisions = sorted(os.listdir(resolved)) if os.path.isdir(resolved) else []
    if len(revisions) != 1:
        raise SystemExit(f"tokenizer-cache: security-downloads.txt names {len(revisions)} revisions of {model}; "
                         f"name the files of one revision, https://huggingface.co/{model}/resolve/<revision>/<file>")
    revision = revisions[0]
    source = os.path.join(resolved, revision)
    files = sorted(os.listdir(source))
    if not files:
        raise SystemExit(f"tokenizer-cache: no file of {model} at {revision}")
    entry = os.path.join(cache, "models--" + model.replace("/", "--"))
    snapshot = os.path.join(entry, "snapshots", revision)
    os.makedirs(snapshot, exist_ok=True)
    for name in files:
        shutil.copyfile(os.path.join(source, name), os.path.join(snapshot, name))
    os.makedirs(os.path.join(entry, "refs"), exist_ok=True)
    with open(os.path.join(entry, "refs", "main"), "w", encoding="utf-8") as handle:
        handle.write(revision)
    print(f"tokenizer-cache: {model} at {revision}: {', '.join(files)}", flush=True)
    return snapshot


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("usage: tokenizer-cache.py DOWNLOADS MODEL CACHE")
    lay_out(*sys.argv[1:])
