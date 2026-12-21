# OS4 Test Bridge v0.2.0 Release Notes

## Accepted functionality

- Protocol v1-compatible VS Code, host, and AmigaOS guest distribution set.
- Build-only workflow support for project requests (`RUN_PROGRAM=no`) with request/adapter contract validation.
- Preserved bounded request/response transport model and diagnostics integration in VS Code Problems.
- Native-confirmed guest agent and accepted build-only adapter identities retained in release artifacts.

## Maintenance and packaging improvements

- Distribution documentation aligned to v0.2.0 while preserving historical v0.1.0 records.
- Canonical MIT license included across all three distribution packages.
- Marketplace extension identity aligned to `CatHouseStudio.os4-test-bridge`.
- Packaging evidence refreshed with checksums and runtime-invariance confirmation for executable/runtime payloads.

## Known limitations

- Marketplace README artwork links target canonical repository asset paths and require those assets to exist on the public remote.
- No debugger integration in this release.
- MorphOS bridge is not part of this release.
- FlowerPot and other emulator arrangements remain unvalidated in release evidence.
