# Fixtures

- `jfk.wav`: the speech sample `samples/jfk.wav` of [whisper.cpp](https://github.com/ggml-org/whisper.cpp), 11 seconds of John F. Kennedy's inaugural address of 1961, 16kHz mono, a public domain recording.
- `harbour.md`, `mountain.md`, `river.md`: three documents on three subjects; the question about the fishing boats belongs to the harbour alone.
- `refused.md`: a document that ends in the marker `E2E-REFUSED-INPUT`, the text the stand-in has LiteLLM refuse while it is armed for it.
- `scan.pdf`: one page whose text, the timetable of the ferry Stella Maris, lies only in a picture, set in Noto Sans; the PDF has no text layer.
- `document.rst`: the document of the import check; the browser image writes it as EPUB, ODT and DOCX with the pandoc of the image under test.
- `plain.pdf`: one page whose text, the name of the lighthouse keeper of `document.rst`, lies in the text layer of the PDF, set in Helvetica.
