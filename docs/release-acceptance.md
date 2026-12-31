# Release acceptance and account setup

Career Workspace remains a development preview until the native trust, integration and acceptance gates below pass. The project works independently of the personal application edition. Its default workspace is empty and the source contains only fictional test profiles.

## Required owner actions

| Requirement | Owner action | Maintainer follow-through |
|---|---|---|
| macOS Developer ID | Enroll or identify an existing Apple Developer Program team, accept Apple's terms and complete account verification. Individual membership is usually US $99/year. Approve use of the verified publisher identity. | Prepare the Developer ID Application certificate and team notarization key with the account holder, configure the protected GitHub environment, sign both architectures, notarize and staple the applications and disk images. |
| Windows code signing | Choose the free SignPath Foundation application or approve a paid alternative. SignPath requires maintainer MFA, an application review and manual signing approval for each release. | Supply the project information, configure the signing policies, build the executable and installer, verify timestamped Authenticode and distribute the authenticated artifacts. |
| Gmail | Sign in to an owner-controlled Google Cloud project, select a public support address and satisfy Google's app verification steps. Approve the real test account consent. | Configure desktop OAuth, prepare scope justification, privacy links and consent demonstration, verify real read-only ingestion and disconnect, then ship the approved public client. |
| Outlook | Sign in to an owner-controlled Entra tenant, authorize public desktop registration and consent using a test mailbox. Organizational tenants may require additional administrator or verified-publisher approval. | Configure delegated permissions, test sign-in, refresh, search and disconnect, then include the public application ID. |
| Native acceptance | Provide access to an Intel Mac and an Apple Silicon Mac, or testers who can run the acceptance checklist. | Conduct cold install, genuine Gatekeeper and window checks, supported OS and accessibility checks, offline and model paths, update/recovery, and uninstall. |

The daily source observation needs two separate seven-day windows. It runs in GitHub Actions without any installed application, personal mailbox or developer account intervention. A human reviewer is needed to independently judge a sample of generated documents. Use only fictional sample applications for this review.

## Signed distribution

The manually dispatched [trusted release candidate workflow](../.github/workflows/trusted-release.yml) runs only with credentials from the `native-release` GitHub environment. Use the approved `main` revision. It produces candidate artifacts and never automatically publishes them. The Windows application is signed before installer assembly, then the installer is signed separately. The Mac application is notarized before creating the signed and separately notarized DMG. Each artifact receipt records the build revision, schema, protocol, catalog digest, native checks and file digest.

For the free signing route, [apply to SignPath](https://signpath.org/apply) and review its [conditions](https://signpath.org/terms). The project's `Code signing policy` is linked from the README. Once accepted, use the following environment configuration:

- Secret `CW_SIGNPATH_API_TOKEN` for the signing integration. Variables `CW_SIGNPATH_ORGANIZATION`, `CW_SIGNPATH_PROJECT`, `CW_SIGNPATH_POLICY`, `CW_SIGNPATH_APP_CONFIG`, and `CW_SIGNPATH_INSTALLER_CONFIG`. The configurations must sign only the project-produced application EXE and setup EXE, enforce Career Workspace product metadata, and return the signed files. The provider requires manual approval for signing requests.
- Optional paid Windows route: Azure Artifact Signing Public Trust, subject to owner approval and identity verification. Create an OIDC federation with subject `repo:abedabadoo/career-workspace:environment:native-release`, assign the certificate profile signer role, configure secrets `CW_AZURE_CLIENT_ID`, `CW_AZURE_TENANT_ID`, `CW_AZURE_SUBSCRIPTION_ID`, and variables `CW_AZURE_ENDPOINT`, `CW_AZURE_SIGNING_ACCOUNT`, `CW_AZURE_CERT_PROFILE`. See [Microsoft signing options](https://learn.microsoft.com/en-us/windows/apps/package-and-deploy/code-signing-options) and [Azure signing action](https://github.com/Azure/artifact-signing-action).
- Mac signing requires the Account Holder's Developer ID Application signing identity and a notarization-capable team API key. Configure `CW_MAC_P12_B64`, `CW_MAC_P12_PASSWORD`, `CW_MAC_CODESIGN_IDENTITY`, `CW_MAC_NOTARY_KEY_B64`, `CW_MAC_NOTARY_KEY_ID`, and `CW_MAC_NOTARY_ISSUER` as encrypted environment secrets. The CI keychain is ephemeral. See [Developer Program enrollment](https://developer.apple.com/programs/enroll/), [Developer ID certificates](https://developer.apple.com/help/account/certificates/create-developer-id-certificates/), and [notarization](https://developer.apple.com/documentation/security/notarizing-macos-software-before-distribution).

Keep signing secrets in the authorized account or protected environment. Never place them in source, chat, release notes or artifacts. The separate pinned Ed25519 update key remains offline. After all three native receipts pass, assemble the manifest using the exact source commit:

```sh
python packaging/sign_manifest.py --version VERSION --tag vVERSION --build COMMIT_SHA --artifacts VERIFIED_ARTIFACTS --signing-key SECURE_LOCAL_KEY
```

Only publish the stable release after the native trust and acceptance results have been recorded. The updater validates the signature, release identity, platform, installer name, SHA-256, native trust and the exact version approved by the user. A consistent database checkpoint is created locally before the installer is opened. The application installer preserves the workspace. Previously downloaded trusted installers with a compatible schema can be reinstalled from Settings. For explicit checkpoint recovery, close the desktop and run the launcher with `--recover-checkpoint CHECKPOINT_FILENAME` and the appropriate data directory if it differs from the default. The recovery retains the current database first. Full signed native rollback still requires acceptance testing.

## Mail provider registration

Google: create a desktop OAuth client and enable Gmail API, request `https://www.googleapis.com/auth/gmail.readonly`, configure the application home and privacy links under the verified project domain, and select a support address. Use the displayed IPv4 loopback redirect and PKCE. Job alert import is opt-in, reads recent matching messages, extracts public posting links and verifies supported employer feeds. Mail contents and tokens stay on the device and the credential vault; no application-operated mailbox backend exists. Google determines whether the scope use case is approved and whether any further security verification is required. See [Google OAuth desktop apps](https://developers.google.com/identity/protocols/oauth2/native-app) and [restricted scope verification](https://developers.google.com/identity/protocols/oauth2/production-readiness/restricted-scope-verification).

Microsoft: register a public mobile/desktop client supporting personal and organizational accounts, platform redirect `http://localhost/api/mail/oauth/callback` and delegated Graph `Mail.Read` with `offline_access`. The running app sends the local port; localhost redirect matching supports an ephemeral port. No client secret belongs in a public Microsoft desktop client. See [desktop registration](https://learn.microsoft.com/en-us/entra/identity-platform/scenario-desktop-app-registration), [redirect restrictions](https://learn.microsoft.com/en-us/entra/identity-platform/reply-url) and [publisher verification](https://learn.microsoft.com/en-us/entra/identity-platform/publisher-verification-overview).

The packaged `oauth_clients.json` remains empty until the provider-approved public client IDs are available. The advanced bring-your-own-client and EML features remain available. After registration, add only public installed-client metadata approved for distribution; real mailbox credentials are never bundled.

## Acceptance checklist

- [ ] Trusted timestamped Windows x64 installer and application; notarized, stapled Intel and Apple Silicon application and DMG.
- [ ] Cold installed application window on supported Windows and both Mac architectures, real Gatekeeper/SmartScreen, older supported OS and scaled display checks.
- [ ] Offline profile, manual role, editable resume, Interests, cover letter, application tracking and archive, plus model path and cancellation on reference devices.
- [ ] Native signed update and rollback with application records and saved documents intact.
- [ ] Provider-approved Gmail and Outlook public clients and real-account consent/refresh/disconnect tests.
- [ ] Two independent seven-day public-source observation windows with at least 30 employers, 95% coverage and less than 1% duplicate leakage. Report unavailable sources separately.
- [x] Fictional fit holdout of 648 comparisons across six technology families and three experience bands. Top-10 precision was 100%, with zero authored hard blockers at 80 or above; 40 of 42 strong labels reached 80.
- [x] Deterministic fictional document holdout of 48 Verified and Rewrite PDFs, including technical, retail, office and transferable service roles. All 48 passed geometry and source-fidelity checks, included Interests, and covered all authored leading priorities in selected experience and the PDF. The slowest render and preparation was 0.22 seconds on the Windows reference device.
- [ ] Independent review of varied source-based resume samples for relevant content and evidence fidelity, including sparse and transferable career profiles.
- [ ] Full Fast/Balanced/Quality model comparison on validated reference hardware, including memory, time and document coverage.
- [ ] Final release privacy audit, dependency and package verification, signed manifest and distribution links.

The current eight-case model holdout on a Windows Vulkan reference device produced 4/8 faithful rewrites and 5/8 relevant examples with Qwen 2B, and 8/8 on both measures with Qwen 4B. The attempted 8B run was blocked by the device's current safe memory budget. These short structured tasks do not establish end-to-end writing time or quality across all careers. Offline verified writing remains available when model calibration or resource checks fail.
