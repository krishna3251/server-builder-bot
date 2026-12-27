# Server Builder Plans

Check a Discord server layout in a terminal or in your own Python project.
The library shares the parser used by Server Builder Bot's `/json_validate`.
It requires Python 3.10+ and discord.py for permission flags. It does not
load bot settings, connect to Discord, or make changes to a server.

From the repository root with a virtual environment activated, run

```sh
python -m pip install .
server-plan examples/minimal-server.json
server-plan --json examples/study-server.json examples/gaming-server.json
```

You can also run `python -m server_builder_plans` with the same arguments.
The CLI reads up to 256,000 bytes of UTF-8 JSON per file. It checks every
file and exits with 0 on success, 1 if any file is invalid or unreadable,
or 2 for incorrect command usage. JSON output contains an array with
`file`, `valid`, and either four counts or an `error`. Error messages may
include names from the input. Keep private layouts out of public build logs.

## Use from Python

```python
from server_builder_plans import parse_plan

plan = parse_plan('{"categories":[{"name":"Study","channels":[{"name":"help"}]}]}')
print(plan["categories"][0]["name"])
```

`parse_plan(text)` accepts a string and raises `ValueError` on a failed
check. If you accept user uploads, enforce `MAX_PLAN_BYTES` before decoding
the input yourself. A successful check covers the template structure and
supported permission rules. Unknown fields may be ignored. Review elevated
role grants, permissions on the target server, hierarchy and capacity before
applying a layout. The server manager has separate rules for forum and stage
channels.

See the [format guide](https://github.com/krishna3251/server-builder-bot/blob/main/examples/JSON_REFERENCE.md)
and [sample layouts](https://github.com/krishna3251/server-builder-bot/tree/main/examples).

## Version 1 catalog

Use integer `schema_version: 1` for new layouts. Older layouts without a
version continue to use version 1. Unknown versions fail validation.
The bundled catalog is curated in the repository. It makes no network
requests and does not indicate an independent review or user adoption.

```python
from server_builder_plans import TITLES, catalog_plan

for key, title in TITLES.items():
    schema = catalog_plan(key)
    print(title, len(schema.get("categories", [])))
```

Each call parses a fresh copy. To contribute, supply matching files in
`examples/` and `server_builder_plans/catalog/`, register the key in
`TITLES` and the bot selector, document access choices, and run the
offline suite. Avoid Administrator, personal information and automatic
assignment. CI checks the bundled plans against the public examples.
