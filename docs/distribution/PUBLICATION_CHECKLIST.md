# OS4 Test Bridge Publication Checklist

## ENGINEERING COMPLETE

- [x] Engineering release closed (Phase 7K Slice 3)
- [x] Runtime/protocol/guest behavior unchanged during publication closure
- [x] Final validation baseline recorded:
  - FINAL_TEST_COUNT=359
  - FINAL_TEST_RESULT=PASS
  - FINAL_SECURITY_RESULT=PASS
  - FINAL_CROSSBUILD_RESULT=PASS

## DOCUMENTATION COMPLETE

- [x] README polished for public technical overview
- [x] Getting-started guide polished for fresh-user setup flow
- [x] GitHub release draft prepared
- [x] Aminet submission draft prepared
- [x] OS4Depot submission draft prepared
- [x] VS Code Marketplace draft prepared
- [x] Compatibility/limitations wording aligned with validated evidence
- [x] No active public doc dependency on local developer paths

## FINAL DISTRIBUTABLE ARTIFACTS

- `CatHouseStudio.os4-test-bridge-0.2.0.vsix`
  - SHA256: `51660dea6166aceb0c65fca844eaf33b3d66c009139bafba4b47a19732430169`
- `os4-test-bridge-host-0.2.0.tar.gz`
  - SHA256: `02067bd6737f612281789f8e4d9f86b2ceb09ed13ca612cdc36219de1663abd7`
- `OS4TestBridge_OS4_0.2.0.lha`
  - SHA256: `241bf1b2b44ee4278c4352a8002fbaaf645ffeceb000098dad747686fdcc0f54`

## USER-SUPPLIED ACCOUNT FIELDS

- [ ] Canonical public repository URL
- [ ] GitHub release page URL
- [ ] Aminet uploader/account fields
- [ ] OS4Depot account/submission fields
- [ ] VS Code Marketplace publisher ID
- [ ] Marketplace listing/support URLs

## UPLOAD/PUBLISH ACTIONS

- [ ] Create GitHub release and upload VSIX/host/OS4 guest artifacts
- [ ] Submit AmigaOS 4 guest archive to Aminet
- [ ] Submit AmigaOS 4 guest archive to OS4Depot
- [ ] Publish extension through VS Code Marketplace account workflow

## POST-PUBLISH URL BACKFILL

- [ ] Replace repository URL placeholders in distribution drafts
- [ ] Replace artifact download URL placeholders in GitHub release text
- [ ] Record Marketplace listing URL in Marketplace draft metadata
- [ ] Record Aminet and OS4Depot public listing URLs

Historical v0.1.0 publication checklist: `docs/distribution/PUBLICATION_CHECKLIST_v0.1.0.md`
