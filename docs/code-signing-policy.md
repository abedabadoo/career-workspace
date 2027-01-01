# Code signing policy

RoleTenon is preparing trusted public release infrastructure. Version 1.0 packages are unsigned and distributed as manual downloads. SignPath Foundation is the selected Windows signing route; admission and signing approvals are pending. macOS Developer ID signing and notarization are deferred.

The maintainer is responsible for reviewing and approving code signing requests for releases from the public repository. Contributions are reviewed by the maintainers. Release candidates are built from the reviewed source revision on the repository's native workflow and independently verified before publication. Only application binaries and installers produced by this project are submitted for Windows signing. Third-party libraries keep their upstream signatures and notices.

The project will publish the signing provider and its required attribution here once the signing agreement is in effect. Users can consult the [privacy policy](privacy.md) and [release acceptance checklist](release-acceptance.md).
