# MyHelper — Low-Level Design (working draft)

## First module: Repository Scanner

Location: `src/myhelper_companion/repository/scanner.py`

### Responsibilities
- Validate a project root.
- Traverse the repository lazily.
- Apply default exclusions.
- Produce relative paths and basic file metadata.
- Reject or safely skip paths that escape the root.

### Initial API contract (to implement)
- `ScanConfig`: immutable configuration for excluded directory names and maximum file size.
- `FileEntry`: metadata for one discovered file.
- `RepositoryScanner`: constructed with a project root and config.
- `scan()`: iterator/generator of `FileEntry` objects.

### Non-goals for this first exercise
- Parsing source code.
- Building an AST.
- Embeddings/vector search.
- Persistent indexing.
- Running shell commands from the scanned repository.

### Design questions to revisit
- How should `.gitignore` be parsed?
- How should unreadable files be reported?
- Should oversized files be skipped or yielded with a flag?
- How do we handle symlinks and filesystem races?
