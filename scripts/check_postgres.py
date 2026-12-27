"""Exercise the CI-only ephemeral database, never an operator-supplied URL."""
import asyncio
import tempfile
from pathlib import Path

from services.builder_storage import DatabaseSettings


async def main():
    with tempfile.TemporaryDirectory() as folder:
        file = Path(folder) / "builder_tools.json"
        file.write_text('{"101":{"delegates":[]}}')
        url = "postgresql://postgres@postgres:5432/builder_ci"
        first, second = [DatabaseSettings(file, url) for _ in range(2)]
        first.db.migrate(file, apply=True)
        await first.load()
        await second.load()
        async with first.reservation(101):
            try:
                async with second.reservation(101):
                    raise AssertionError("Same guild must be locked")
            except RuntimeError as error:
                assert "Another process" in str(error)
            async with second.reservation(102):
                await second.update(102, build_status="pending")
            await first.update(101, delegates=[7])
        async with second.reservation(101):
            assert second.get(101) == {"delegates": [7]}
            assert second.get(102) == {"build_status": "pending"}


if __name__ == "__main__":
    asyncio.run(main())
