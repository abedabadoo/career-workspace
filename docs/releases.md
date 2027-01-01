# Native releases

Install Python 3.13 in the target architecture, then use the project's pinned runtime dependencies and PyInstaller 6.22.3.

```sh
python -m pip install -e ".[desktop,dev]" pyinstaller==6.22.3
python packaging/build_native.py
python packaging/smoke_native.py
```

The native workflow builds Windows x64, Intel macOS and Apple Silicon on separate runners. Windows packages include a portable ZIP and an Inno Setup installer when the compiler is available. macOS packages are native DMGs. Model weights are downloaded separately at the user's request.

Version 1.0 is available as an unsigned manual download for all three target architectures. Windows signing, macOS notarization and physical-device verification are tracked separately. The application can show a link to a newer unsigned release. Installation from the updater requires both an authenticated Ed25519 manifest and a trusted native installer. The release manifest records the edition, repository, version, platform, architecture, filename, exact byte count, digest and native-signature status. The private manifest signing key is held outside the repository.

The public source remains available under MIT. See the [trusted signing and acceptance instructions](release-acceptance.md), [PyInstaller usage documentation](https://pyinstaller.org/en/latest/usage.html) and [GitHub hosted runner reference](https://docs.github.com/en/actions/reference/runners/github-hosted-runners).
