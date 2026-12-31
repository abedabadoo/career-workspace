# Native development releases

Install Python 3.13 in the target architecture, then use the project's pinned runtime dependencies and PyInstaller 6.22.3.

```sh
python -m pip install -e ".[desktop,dev]" pyinstaller==6.22.3
python packaging/build_native.py
python packaging/smoke_native.py
```

The native workflow builds Windows x64, Intel macOS and Apple Silicon on separate runners. Windows packages include a portable ZIP and an Inno Setup installer when the compiler is available. macOS packages are native DMGs. Model weights are downloaded separately at the user's request.

Development bundles are for evaluation. Stable distribution requires trusted Windows code signing and macOS Developer ID signing, notarization and clean-device verification. Only releases with an authenticated Ed25519 manifest and a trusted native installer are offered by the application updater. The release manifest records the edition, repository, version, platform, architecture, filename, exact byte count, digest and native-signature status. The private manifest signing key is held outside the repository.

The public source remains available under MIT. See the [trusted signing and acceptance instructions](release-acceptance.md), [PyInstaller usage documentation](https://pyinstaller.org/en/latest/usage.html) and [GitHub hosted runner reference](https://docs.github.com/en/actions/reference/runners/github-hosted-runners).
