# Contributing

A useful first contribution is a small layout that solves a real community
problem, a regression test for a rejected layout, or a correction to setup
instructions. Explain who will use it and how you verified the change.

## Local checks

Follow the [setup instructions](README.md) through virtual environment
activation. Use a fresh checkout with no production data or credentials.

```sh
python -m pip install -r requirements.txt
python -m pip check
python -m compileall -q server_builder_plans services cogs core engines scripts tests main.py config.py
python -m unittest discover -s tests -v
```

For a quick iteration run
`python -m unittest discover -s tests -p "test_offline_tools.py" -v`.
To check distribution packaging, run `python -m pip wheel . --no-deps -w dist`
and install the resulting wheel in a clean environment outside the checkout.

## Where to change code

- `server_builder_plans/schema.py` holds the shared validation rules. Keep it independent of bot settings and network calls.
- `services/template_service.py` loads examples and handles optional AI drafts.
- `services/json_builder.py` checks live permissions and executes builds.
- `cogs/` contains the Discord command handlers. Keep permission and confirmation checks in place.
- `tests/` holds offline tests. Use synthetic IDs and test doubles for external services.

Check both accepted and rejected inputs. Keep published examples aligned
with the bot's example selector. For live testing use a disposable server
and keep cleanup disabled.

## Sending a change

Fork the project, create a branch, and open a pull request against `main`.
Describe the change and paste the checks you ran. Note any integration you
could not test. Remove secrets, member data and server identifiers. Use
[private reporting](SECURITY.md) for security concerns.
