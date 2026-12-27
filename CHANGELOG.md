# Change log

## Unreleased

### Bot 2.4.0-rc.1

- Run the health endpoints on Waitress. Update dependencies before restarting.
- Keep voice-channel management and membership metadata. No voice audio
  libraries are required. Skip only the two optional audio startup notices.
- Default to warning on new servers. Preserve existing anti-ping settings.
- Separate recent delivery outcomes from historical failures. Handle blocked
  inboxes and temporary DM limits separately. Try a private text summary when
  Discord rejects a report for permissions or size.
- Read the [upgrade instructions](docs/operations.md#server-butler) before restarting.

### Builder updates

- Added private comparison, English and Hinglish architecture requests,
  structural backups, incident review and server-specific inspections.
- Additive builds skip exact matches. Conflicts and changed settings require
  review. Only recorded role IDs are eligible for new access rules.
- AI plans always require confirmation. The slash preset builder removes
  elevated grants by default. Destructive cleanup requires a verified backup
  and a separate deletion confirmation.
- Added two layouts, version checks, optional container and SQL support,
  and a separate dashboard that exports drafts for Discord review.
- See [validation and release gates](docs/roadmap.md). Live server behavior,
  multi-replica operation and automatic restore are not verified.
