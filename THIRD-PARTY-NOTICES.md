# Third-party notices

- **OpenCode v2.5.1:** MIT license; the original [license text](licenses/OpenCode-MIT.txt) is preserved. `native/opencode_lock.json` pins the official release archive and the executable inside it. The build verifies both and includes the license and the source record in the app. The executable is not checked into this repository, and it keeps the signature of its publisher.
- **CPython 3.12.16 / python-build-standalone:** the pinned upstream archive and hash are recorded in `native/runtime_lock.json`. `native/bundle_runtime.py` verifies the archive and extracts the upstream license notices and component manifest into the runtime bundle. The source repository contains neither the downloaded archive nor runtime binaries.
- **Playwright:** optional browser-test development dependency only, installed by the developer. It is not bundled into the application.
