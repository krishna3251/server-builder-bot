# Security

## Reporting a problem

Use **Security → Report a vulnerability** on GitHub if that option is
available. If it is unavailable, open a public issue asking the maintainer
for a private contact channel. Keep the issue free of technical details,
personal information, logs, and credentials.

In private, include the affected commit, the expected and observed behavior,
and a minimal reproduction using a disposable server and fictional data.
Remove all tokens, webhook URLs, connection strings, IDs and member messages.

## Running the bot

- Keep `.env`, local data, SQLite files, backups and logs outside version
  control. If a credential is exposed, revoke or rotate it at the provider
  before cleaning copies. Removing a file alone leaves its history intact.
- Limit permissions to the features you use. Review AI drafts and privileged
  roles before confirming a layout. Keep destructive cleanup disabled.
- Restrict access to runtime data and health endpoints. Review who receives
  Butler reports and what the bot retains [before deployment](docs/operations.md#server-butler).
- Treat private server layouts and validation errors as confidential.
  Use invented names and counts in public examples and issue reports.
