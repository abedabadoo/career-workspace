# RoleTenon

RoleTenon (formerly Career Workspace in early previews) is an independent, local-first open-source job search and resume application. Version 1.0 is the first public release.

## RoleTenon 1.0

Version 1.0.0 includes an isolated local workspace, resumable onboarding, reviewed PDF/DOCX and profile JSON import, local application tracking, job qualification assessment and an editable resume workflow. The application starts with an empty profile.

Configure employer boards in Settings, or choose from the technology starter catalog. Start a single search or enable background monitoring. Greenhouse, Lever (including Europe), and Ashby are supported through their published job feeds. The app records source outcomes, applies local job preferences, and preserves posting dates when they can be established. Each reviewed posting shows qualifications, supporting profile evidence and gaps. Posting recency affects opportunity order independently of qualification fit.

Open an opportunity in the resume workspace or paste a posting. Adjust ranked priorities, choose verified wording, source-based rewriting or hypothetical achievement inspiration, and edit the selected experience and skills. Quick Part-Time emphasizes transferable experience and saved availability. Check the actual PDF preview and export a checked copy to a location of your choice. Previous checked files remain available for recovery. Letter uses the original fixed layout; A4 and a two-page limit are optional. Interests are included from the source profile.

The optional local model chooser inspects CPU, memory, graphics and free disk space. It compares pinned Qwen and Ministral GGUF models and provides a local calibration test. Model downloads are opt-in, resumable and checked against published SHA-256 hashes. Managed inference uses a private loopback llama.cpp process with memory and time limits. An explicitly tested user-owned compatible endpoint is also available for manual writing. Offline writing is available throughout.

Cover letters are prepared manually from a saved opportunity or the resume editor. Settings include selective password-encrypted archives, private-folder application synchronization, EML import, advanced read-only mailbox connections using a registered desktop OAuth client, and Chrome companion pairing. [Download RoleTenon](https://github.com/abedabadoo/career-workspace/releases/latest) for Windows x64, Intel macOS or Apple Silicon. Version 1.0 installers are unsigned and available by manual download. Native signing and additional device verification are ongoing; authenticated in-app installation remains limited to trusted signed packages. Mail integrations are optional; manual EML import and user-registered desktop clients are available. Provider consent policies determine whether a mailbox can be connected.

## Run locally

Python 3.13 is required.

~~~sh
python -m venv .venv
# Activate the environment for your shell.
python -m pip install -e ".[dev]"
python -m career_workspace --browser
~~~

For the optional native web-view shell, install the desktop extra and run the application without the browser flag.

~~~sh
python -m pip install -e ".[desktop,dev]"
python -m career_workspace
~~~

The first launch creates an independent application-data directory. Use the data-dir option to select a fresh directory for a development workspace.

## Privacy

Applicant information is stored on the user's device. Search requests read only explicitly selected public employer boards, with monitoring controlled in the workspace. Qualification analysis and managed model inference take place locally. A separately configured user-owned writing endpoint receives selected material only for manual writing requests. Explicit model downloads contact the published model and runtime hosts. The application has no analytics, account system, remote control or automatic submission. The record backup contains profile, preferences and application records. Store these exports and saved PDFs securely.

## Development checks

~~~sh
python -m pytest
python tools/check_public_tree.py --history
~~~

See [development boundaries](docs/development.md) and [third-party notices](THIRD_PARTY_NOTICES.md).
Read the [privacy policy](docs/privacy.md), [integration setup](docs/integrations.md) and [native development release instructions](docs/releases.md), [code signing policy](docs/code-signing-policy.md), and [release acceptance checklist](docs/release-acceptance.md).
