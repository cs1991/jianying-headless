# Reverse Analysis Evidence

Versioned reports should record the exact application version, architecture,
SHA-256 of every analyzed binary, analysis tool versions, reproducible commands,
key findings, and unresolved questions. Treat RVAs and inferred layouts as
specific to the recorded binary hash; do not carry them to another build without
rechecking.

## Current Windows Record

[`windows-ghidra-setup.md`](windows-ghidra-setup.md) is the sanitized,
source-controlled summary for Jianying Pro 11.6.0.14552. It records target
fingerprints, Ghidra/REA versions, function-level observations, runtime probe
boundaries, and references to retained local work files.

## Local Analysis Projects

The raw projects, decompiler databases, REA request/response JSON, generated
pseudocode, Java inspection scripts, and probe executables are kept under
`work/windows-ghidra/`. The analysis engine archive and installation are under
`work/analysis-engines/`. The repository ignores `/work/`, so these artifacts do
not enter normal Git status or commits.

Ghidra project databases are useful for continuing analysis of the exact input
binary and for guided comparison with a later version. They are large,
mutable, version-bound databases and may contain substantial binary-derived
data. Keep them in a separate backed-up local or controlled artifact archive,
not in the source repository. Preserve the matching target binaries separately
and verify their hashes before reopening a project.

For a later Jianying build, create a new version-specific report rather than
overwriting this one. Record new hashes and tool versions, then use Ghidra
Version Tracking or a binary-diff workflow to map stable symbols and functions;
revalidate every migrated RVA and behavioral conclusion against the new files.
Commit sanitized text reports and parameterized inspection scripts only. Keep
application binaries, Ghidra `.rep` databases, machine-specific paths, and probe
build outputs outside Git.
