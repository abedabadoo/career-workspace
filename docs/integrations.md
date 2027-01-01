# Optional integrations

## Cover letters and portability

Open a permitted posting and choose Cover letter, or use the same action in the resume workspace. Review the proposed draft, edit the wording, refresh the PDF preview and confirm it before saving. The letter can be generated from a sparse profile and requires no previously saved resume. An installed local model can optionally rewrite the letter using the applicant's instructions and supplied company context. Previously saved letters can be reopened for editing.

In Settings, select the archive sections to export or restore. Choose an optional password to encrypt the whole archive using AES-256-GCM with a scrypt-derived key. Document archives include checked PDFs and their related posting data and drafts. Confirm before restoring profile or preferences. A restored draft can be previewed again.

Use Export profile JSON in Settings for a profile-only file. In Profile, choose a JSON export from RoleTenon, JobPilot or ResumeForge, review the imported fields, and save when ready. The import does not inspect other installed applications or their local folders. Unassigned legacy evidence is displayed for review instead of being attributed to an employer automatically.

For application synchronization, configure the same privately synchronized folder on each computer, using the appropriate local path. Each device retains its own workspace and writes application-state events to a dedicated directory. Enable automatic checks or select Sync now. You may offer a profile or search preferences; the receiving device lists differences for explicit replacement. Use archives for checked PDFs and document drafts.

## Email alerts

Import an EML message downloaded from your mailbox. The app extracts public posting URLs, groups recognized Greenhouse, Lever and Ashby openings, and checks their public job feeds. Unknown or unavailable links remain available for manual review. Email arrival time is never used as a posting date.

The advanced mailbox connector requires a registered desktop client belonging to the user. Gmail uses a Google desktop OAuth application with the readonly Gmail scope. Outlook uses a Microsoft Entra public-client application with delegated Mail.Read and offline_access. Register the loopback redirect shown in Settings as required by the provider. Outlook uses localhost for dynamic port matching, while Gmail uses the IPv4 loopback address. The scan checks up to 100 matching messages and reports incomplete reads. The public distribution ships without shared OAuth client credentials. EML import works independently of provider registration and remains available when a mailbox connection is declined. Consent, organization policies and provider app review may constrain access.

Provider guides: [Google desktop OAuth](https://developers.google.com/identity/protocols/oauth2/native-app), [Google Gmail scope verification](https://developers.google.com/workspace/gmail/api/auth/scopes), [Microsoft public-client registration](https://learn.microsoft.com/en-us/entra/identity-platform/scenario-desktop-app-registration).

## User-owned writing endpoint

Under Settings, open the advanced model endpoint section to enter the OpenAI-compatible API base URL ending in /v1, its model identifier, and an optional API key. Loopback addresses may use HTTP; other hosts require HTTPS. Testing sends a fictional prompt and requires a usable structured response before selecting the endpoint. Manual resume and cover letter drafting sends only the job and evidence material needed for the requested writing operation, as described in the interface. Automatic drafts use offline writing when this endpoint is selected. Use the local model or offline writing choices at any time, or disconnect the endpoint to remove its saved credential.

## Chrome companion

For development, open Chrome Extensions, enable Developer mode and load the repository's extension directory unpacked. Create a pairing code from desktop Settings. Enter the shown loopback address and code into the popup within five minutes. Read the active tab, review the extracted details and choose Save opportunity or Mark applied. Revoke pairing in the desktop application at any time.

The extension uses activeTab, scripting, storage and localhost access. It creates no remote connection and never submits job applications.
