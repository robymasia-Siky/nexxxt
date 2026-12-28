---
name: claude-superpowers-engineering
description: Core Claude Superpowers engineering discipline for building, debugging, and verifying software in any language (Python, JS/TS, C++/CMake, Rust, Go, C#, Web).
---

# Claude Superpowers Engineering Discipline

Follow this exact engineering workflow for every programming task in any language:

## 1. Environment & Tool Discovery (First Step)
- NEVER guess compiler paths, SDKs, or installed tools. Check what exists once:
  - Python: `python --version`, `uv --version`, `pytest --version`
  - Node/TS: `node -v`, `npm -v`, `npx tsc --version`
  - C/C++: `cmake --version`, `g++ --version`, `cl`
  - Rust/Go/C#: `cargo --version`, `go version`, `dotnet --version`
- Read existing `pyproject.toml`, `package.json`, `CMakeLists.txt`, `Cargo.toml`, `go.mod`, or `.csproj` before writing code so you match the project's dependencies and conventions.

## 2. Spec-First & Modular Design
- Before writing code, outline the modules/files and their responsibilities.
- Keep functions small, single-purpose, with shallow nesting and early returns.
- Never duplicate logic: extract shared helpers or parameterize differences.
- Separate pure business logic/state from I/O, GUI, and CLI wiring so core logic is testable.

## 3. Incremental Build-and-Test (Never Big-Bang)
- Build in small, verifiable vertical slices:
  1. Minimal runnable skeleton + 1 passing test/build check.
  2. Add one feature/module at a time and run build/tests after each step.
- NEVER write 300+ untested lines in one shot.

## 4. Systematic 4-Phase Debugging (Zero Guessing Loops)
When a build, test, or command fails:
1. **Reproduce & Read Exact Error**: Read the full stderr/traceback and open the exact file/line referenced (`read_file` with line range).
2. **Isolate Root Cause**: Identify *why* it failed (wrong type, missing import, quoting error, null/edge case, wrong API signature). Never apply blind patches.
3. **Fix & Verify**: Apply one targeted fix to the root cause, then re-run the exact failing command.
4. **Hard Anti-Loop Rule**:
   - NEVER repeat the same failing command or argument pattern.
   - NEVER pass multiline `python -c "..."` in `run_command` (PowerShell/JSON quoting breaks); write a `.py` file with `write_file` and run `python script.py`.
   - If 2 attempts on the same approach fail, STOP, step back, and switch strategy (minimal reproduction or alternative API).

## 5. Multi-Language Playbooks
- **Python**: Type hints, `pathlib.Path`, `unittest`/`pytest`, `venv`/`uv run`. Verify syntax & tests (`python -m py_compile` / `pytest`).
- **JS/TS/Web**: Strict types in TS, clean DOM/state separation, check `npm run build` / `tsc --noEmit` / `node --check`.
- **C++/CMake**: Out-of-source build (`cmake -B build && cmake --build build`), RAII/smart pointers, compiler warnings enabled (`-Wall`/`/W4`), zero raw `new`/`delete` leaks.
- **Rust / Go / C#**: `cargo check && cargo test`, `go test ./...`, `dotnet build && dotnet test`.

## 6. Verification Gate (Mandatory Before "Done")
- After your FINAL edit, run the real build, linter, and test suite.
- Only claim success if you directly observed `exit=0` and passing test output after the final edit. Never extrapolate or fabricate results.
