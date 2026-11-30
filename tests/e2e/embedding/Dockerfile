# llama.cpp with the embedding model bge-base-en-v1.5 as GGUF, for amd64 and
# arm64; the model is part of the image, so the server reaches nothing outside
# the stack. Its vectors have 768 values, the all-MiniLM-L6-v2 of version 1.0.0
# 384, so the upgrade check sees a knowledge base and a chat file of 1.0.0 fail
# before the reindex, as a deployment does with text-embedding-3-small.
FROM ghcr.io/ggml-org/llama.cpp:server
ADD https://huggingface.co/CompendiumLabs/bge-base-en-v1.5-gguf/resolve/main/bge-base-en-v1.5-q8_0.gguf \
    /models/bge-base-en-v1.5-q8_0.gguf
# ADD writes a download readable for root alone
RUN chmod 0755 /models && chmod 0644 /models/bge-base-en-v1.5-q8_0.gguf
USER 65534:65534
# BGE takes the vector of its first token, CLS
CMD ["--model", "/models/bge-base-en-v1.5-q8_0.gguf", "--embeddings", "--pooling", "cls", "--host", "0.0.0.0", "--port", "8080"]
