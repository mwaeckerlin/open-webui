# whisper.cpp with the speech model tiny.en, built from its latest release:
# the image whisper.cpp publishes exists for amd64 only, the pipeline also
# tests on arm64. The server answers OpenAI's /v1/audio/transcriptions and
# converts every audio format with ffmpeg.
FROM alpine AS build
RUN apk add --no-cache build-base cmake curl
RUN latest="$(curl -fsSI --retry 10 --retry-all-errors --retry-delay 10 https://github.com/ggml-org/whisper.cpp/releases/latest \
        | tr -d '\r' | sed -n 's|^[Ll]ocation:.*/tag/\([^[:space:]]*\).*|\1|p')" \
    && test -n "${latest}" \
    && curl -fL --retry 10 --retry-all-errors --retry-delay 10 -o /tmp/whisper.tar.gz \
         "https://github.com/ggml-org/whisper.cpp/archive/refs/tags/${latest}.tar.gz" \
    && install -d /src \
    && tar -xzf /tmp/whisper.tar.gz --strip-components=1 -C /src
RUN cmake -S /src -B /build -DCMAKE_BUILD_TYPE=Release -DBUILD_SHARED_LIBS=OFF -DGGML_NATIVE=OFF \
      -DWHISPER_BUILD_TESTS=OFF -DWHISPER_BUILD_EXAMPLES=ON -DWHISPER_SDL2=OFF
RUN cmake --build /build --target whisper-server -j "$(nproc)"

FROM alpine
RUN apk add --no-cache ffmpeg libstdc++ libgomp
COPY --from=build /build/bin/whisper-server /usr/local/bin/whisper-server
ADD https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-tiny.en-q8_0.bin /models/ggml-tiny.en-q8_0.bin
# ADD writes a download readable for root alone
RUN chmod 0755 /models && chmod 0644 /models/ggml-tiny.en-q8_0.bin
# --convert writes the converted audio into the working directory
WORKDIR /tmp
USER 65534:65534
EXPOSE 8080
HEALTHCHECK --interval=5s --timeout=5s --start-period=60s --retries=30 \
  CMD ["wget", "-q", "-O", "/dev/null", "http://127.0.0.1:8080/"]
ENTRYPOINT ["/usr/local/bin/whisper-server", "--model", "/models/ggml-tiny.en-q8_0.bin", "--host", "0.0.0.0", "--port", "8080", \
            "--inference-path", "/v1/audio/transcriptions", "--convert"]
