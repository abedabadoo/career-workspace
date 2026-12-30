# Career Workspace

Career Workspace is the working name of an independent, local-first open-source job search and resume application. It is currently an early development build.

## Development status

The first milestone includes an isolated local workspace, resumable onboarding, reviewed profile import, local application tracking, a direct Greenhouse board search, hardware inspection, and verified one-page PDF creation. The application starts with an empty profile.

Direct board searches currently list all the available openings. Qualification filtering and scoring, the full writing-mode editor, managed model downloads, background monitoring, mail integrations, private-folder synchronization, and native release packaging are planned work. No model, account, or cloud service is required for this development build.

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

Applicant information is stored on the user's device. The application communicates with the public Greenhouse endpoint only through an explicitly started board search. It has no analytics, account system, remote control or automatic submission. A prototype backup contains the profile, preferences and application records. Store exports securely.

## Development checks

~~~sh
python -m pytest
python tools/check_public_tree.py --history
~~~

See [development boundaries](docs/development.md) and [third-party notices](THIRD_PARTY_NOTICES.md).
