# ADR-004 Scanner privacy and ignore rules

## Status

Accepted.

## Decision

Skip symlinks and paths that resolve outside their original location. Exclude
common credential paths by default and require explicit configuration to include
them. Always exclude Git's internal directory.

Use PathSpec for root and nested `.gitignore` patterns. Scanning does not
require Git and does not consult the Git index, global excludes or
`.git/info/exclude`.

## Consequences

Local discovery works without invoking repository commands. Ignore results can
differ from Git for tracked files or rules outside `.gitignore`. Credential
patterns are a first filter and cannot guarantee that other files contain no
secrets. Path checks during discovery do not eliminate filesystem races.
