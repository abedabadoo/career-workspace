# Third-party notices

The project's first-party code is licensed under the MIT License. The original public project copyright notice is included in LICENSE.

The fixed-geometry PDF renderer, file inspection routines, requirement extraction and verified posting identity components derive from existing MIT-licensed JobPilot and ResumeForge code. They have been extracted without applicant data or personal settings. The new interface and persistence layer use their own application identity.

Bundled Liberation Sans font files retain their SIL Open Font License and original notices in src/resume_engine/fonts/LICENSE.txt.

Runtime and development dependencies retain their own licenses, including FastAPI, Uvicorn, Starlette, Pydantic, HTTPX, psutil, pdfplumber, pypdf, ReportLab, lxml, pytest and the optional pywebview shell. The public native distribution will include verified dependency and runtime notices before it is released. No model weights are bundled.

Optional on-demand inference uses [llama.cpp](https://github.com/ggml-org/llama.cpp) (MIT) and pinned GGUF conversions of [Qwen3.5](https://huggingface.co/Qwen) and [Ministral 3](https://huggingface.co/mistralai) (Apache-2.0). The original model cards, conversion repositories, exact revisions and filenames are listed in the local model catalog. Users download the selected weights and runtime from their respective upstream hosts.
