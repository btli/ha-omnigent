# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- Browser sign-in to Omnigent servers that use OIDC, with token refresh, a warning
  before the sign-in ends, reauthentication, and revocation when the entry is removed.
- Options for the agents, launch settings, permission modes and projects Home
  Assistant may use, and a home project for sessions it starts.
- Conversation agents as config subentries, with holding replies for long requests.
- The **Omnigent** LLM API for other Assist agents.
- `omnigent.start_session`, `omnigent.send_message` and `omnigent.get_status` actions.
- Background tracking of long requests, with announcements on the asking satellite
  or a notify service.
- Active requests, Pending approvals, Connected and Activity entities, plus
  diagnostics.

[Unreleased]: https://github.com/btli/ha-omnigent/commits/main
