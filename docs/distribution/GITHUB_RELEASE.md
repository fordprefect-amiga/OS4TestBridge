# OS4 Test Bridge 0.2.0

## Release title

OS4 Test Bridge 0.2.0 — VS Code + Linux host + AmigaOS 4 guest distribution set

## Overview

OS4 Test Bridge provides a typed, bounded workflow that connects VS Code on Linux to AmigaOS 4 build/run execution through a Linux host bridge and shared transport contract.

## Main features

- VS Code target validation and project workflow commands
- Toolchain discovery for GCC/VBCC/assembler families
- Structured request/result execution model
- Problems-integrated diagnostics from target-side compilation

## Security and execution model

- Typed, bounded operations
- No arbitrary shell passthrough
- No arbitrary compiler-flag passthrough
- Safe relative project path handling
- Structured request/result correlation and validation

This is an engineering safety model, not a formal security certification.

## Artifacts

- `CatHouseStudio.os4-test-bridge-0.2.0.vsix` (VS Code extension package)
- `os4-test-bridge-host-0.2.0.tar.gz` (Linux host package)
- `OS4TestBridge_OS4_0.2.0.lha` (AmigaOS 4 guest package)

## SHA256

- `CatHouseStudio.os4-test-bridge-0.2.0.vsix`  
  `51660dea6166aceb0c65fca844eaf33b3d66c009139bafba4b47a19732430169`
- `os4-test-bridge-host-0.2.0.tar.gz`  
  `02067bd6737f612281789f8e4d9f86b2ceb09ed13ca612cdc36219de1663abd7`
- `OS4TestBridge_OS4_0.2.0.lha`  
  `241bf1b2b44ee4278c4352a8002fbaaf645ffeceb000098dad747686fdcc0f54`

## Validated environment

- Linux Mint host
- Kyvos/QEMU Sam460EX
- AmigaOS 4.1
- Real AmigaOS 4 GCC 11.5 toolchain

Expected-compatible: other AmigaOS 4 setups with equivalent shared transport, process execution, and supported SDK/toolchain behavior.
Not yet validated: FlowerPot and other emulator arrangements.

## Quick-start pointer

See:

- [README.md](../../README.md)
- [GETTING_STARTED.md](../GETTING_STARTED.md)

## Known limitations

- No debugger integration in this release
- MorphOS bridge is not part of this release
- Advanced compiler/toolchain combinations may require future updates

## License

License: MIT. See the repository LICENSE file for details.

## Project links

- Repository URL: https://github.com/fordprefect-amiga/OS4TestBridge
- Release URL: https://github.com/fordprefect-amiga/OS4TestBridge/releases/tag/v0.2.0

Historical v0.1.0 release record: `docs/distribution/GITHUB_RELEASE_v0.1.0.md`
