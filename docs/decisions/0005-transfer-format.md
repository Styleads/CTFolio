# Bounded profile and event transfers

**Status** Accepted

Portable data must survive a change of machine without restoring installed tools, trusting instructions in files, or leaking private free text. A recursive workspace archive would require filtering arbitrary files and handling links, compression and extraction paths.

Use an uncompressed framed stream. Its first eight bytes are ASCII `CTfolio` and LF, followed by a four-byte big-endian unsigned manifest length, UTF-8 JSON manifest and concatenated member bytes in manifest order. The manifest has integer `schema_version` 1, `type` of `event` or `profile` and a `members` array. Each entry contains a unique `path`, integer byte `size` and lowercase hex `sha256`. Require exactly one matching `event.json` or `profile.json`. Event attachments use `attachments/<sha256>`. No other paths, member types, trailing data or duplicate JSON keys are valid. Limits are 128 KiB of manifest, 16 MiB of record JSON, 512 attachments of up to 64 MiB each and 128 MiB total payload.

Build a projection of the current event, with revision references and explicit omissions. Use challenge schema 3 for records with omitted candidate values so older readers stop. Rebuild views in a private sibling directory and publish by rename. Import profile rows through SQLite transactions with a backup and stage additions for retry. Keep imported lessons pending by default. Existing conflicting data prevents a merge.

The format trades compression and exact rollback for bounded parsing and a narrow set of outputs. Keep original workspaces for archival recovery. See [transfer instructions](../transfers.md).
