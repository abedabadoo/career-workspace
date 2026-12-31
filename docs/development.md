# Development boundaries

This independent public workspace is the first implementation stage of a combined job discovery and document application. It does not require an existing application or import any local profile automatically.

The product starts on loopback with its own workspace marker, process lock and random browser session. A directory already belonging to an unrelated application is rejected. The profile is always local and starts empty.

Working functions in 0.0.3 include:

- Manual profile review and PDF/DOCX/paste text inspection, including separate skills, certifications, education and interests.
- Versioned local application records, exact posting identity, alternate links, removal tombstones and posting-age cleanup.
- Configured Greenhouse, Lever and Ashby boards, opt-in background monitoring, bounded requests, retry delays and grouped source outcomes. See the [Greenhouse Job Board API](https://docs.greenhouse.io/job-board.html), [Lever Postings API](https://github.com/lever/postings-api) and [Ashby public job posting API](https://developers.ashbyhq.com/docs/public-job-posting-api).
- Local qualification scoring with source excerpts, education and experience pathways, occupational and work-country checks, and a separate recency-based recommendation order.
- Job-targeted resume drafts with editable priorities, source statements, reviewed rewrites and explicitly hypothetical examples; Quick Part-Time uses transferable evidence and saved availability. Automatic draft preparation is optional and respects local resource settings.
- Actual PDF previews, the original fixed US Letter geometry, optional A4 and two-page output, immutable checked versions, native file selection and recoverable exports.
- Local model inspection, comparison, managed downloads, calibration and a single private inference process. Offline writing remains available.
- A versioned backup of profile, preferences and tracking records, with an explicit restore preview.

Fit values are deterministic estimates of the saved evidence available for a posting. Source coverage depends on the configured boards. Greenhouse publication dates are checked through the exact job endpoint when necessary and within a bounded request budget. Ashby supplies a last-publication date; Lever's public listing contract does not provide a posting date. Unknown dates remain visible as such.

Before public native packaging, complete broader qualification and source-coverage calibration, model evaluation on additional hardware, document archive portability, verified updates, signing, native compatibility and the full release privacy gate.

## Local writing models

The catalog pins exact model repository revisions, filenames, byte counts and SHA-256 digests. It currently offers Qwen3.5 and Ministral 3 in several sizes and quantizations. Runtime archives are similarly pinned. The compatibility matrix includes Windows x64 CPU/Vulkan, Apple Silicon Metal/CPU, Intel macOS CPU and Linux x64 CPU. Windows CPU and Vulkan have been exercised with both families; the Mac runtime archives have been inspected, and execution on Mac hardware remains to be verified.

Hardware recommendations reserve memory and disk space for normal use, and distinguish estimated capacity from currently available resources. Size and quantization indicate capacity and resource tradeoffs. The two-task synthetic calibration measures local response speed, memory pressure and evidence/keyword fidelity within those tasks. Model output is treated as an editable suggestion and checked against source evidence in rewrite mode.

Sources: [llama.cpp server](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md), [current pinned runtime](https://github.com/ggml-org/llama.cpp/releases/tag/b13844), [Intel Mac runtime](https://github.com/ggml-org/llama.cpp/releases/tag/b12189), [Qwen3.5 model card](https://huggingface.co/Qwen/Qwen3.5-4B), [Ministral 3 model card](https://huggingface.co/mistralai/Ministral-3-3B-Instruct-2512).

## Mail integration feasibility

The planned Gmail connector requires an installed-application OAuth client and provider review for public use of the readonly mail scope. Google classifies this scope as restricted. The local-only design is intended to avoid transferring mailbox data through application-operated servers; verification requirements still apply, and the approved use case must be evaluated before registration or distribution. See [Gmail scopes](https://developers.google.com/workspace/gmail/api/auth/scopes), [restricted scope verification](https://developers.google.com/identity/protocols/oauth2/production-readiness/restricted-scope-verification) and [desktop OAuth](https://developers.google.com/identity/protocols/oauth2/native-app).

Outlook can use an interactive public-client registration with delegated Microsoft Graph Mail.Read consent for personal and eligible organizational accounts. Organization policies can restrict consent. See [desktop registration](https://learn.microsoft.com/en-us/entra/identity-platform/scenario-desktop-app-registration) and [Graph permissions](https://learn.microsoft.com/en-us/graph/permissions-reference). Registration, token storage, revocation, mail ingestion and provider acceptance remain subsequent work.

Every new fixture must be fictional. Generated documents, applicant profiles, credentials, runtime databases, downloads and real evaluation records belong outside Git. The public-tree check verifies the current tracked content or all committed objects when the history flag is supplied.
