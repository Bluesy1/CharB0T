import os
import pathlib

import asyncpg
import asyncpg.cluster
import pytest
import pytest_asyncio


if os.name != "nt":
    import uvloop

    # Test under uvloop on non windows OSes
    def pytest_asyncio_loop_factories(config, item):
        return {
            "uvloop": uvloop.new_event_loop,
        }


@pytest.fixture(scope="session")
# pyrefly: ignore[bad-return]
def cluster() -> asyncpg.cluster.TempCluster:  # pyright: ignore[reportInvalidTypeForm]
    """Create the temp database cluster"""
    test_cluster = asyncpg.cluster.TempCluster()
    test_cluster.init()
    test_cluster.start(port="dynamic")
    yield test_cluster  # pyright: ignore[reportReturnType]
    test_cluster.stop()


@pytest_asyncio.fixture(scope="function")
# pyrefly: ignore[bad-return]
async def database(cluster) -> asyncpg.Pool:  # pyright: ignore[reportInvalidTypeForm]
    """Create a database pool for a test."""
    pool: asyncpg.Pool[asyncpg.Record] = await asyncpg.create_pool(**cluster.get_connection_spec(), database="postgres")
    await pool.execute((pathlib.Path(__file__).parent.parent.parent / "schema.sql").read_text())
    await pool.execute("INSERT INTO users (id, points) VALUES (1, 50)")
    await pool.execute(
        "INSERT INTO banners (user_id, quote, color, cooldown, approved) VALUES (1, $1, $2, now(), FALSE)"
        " ON CONFLICT DO NOTHING",
        "Lorem ipsum dolor sit amet, consectetur adipisci elit, sed eiusmod tempor incidunt ut labore et dolo",
        str(0x3498DB),
    )
    yield pool  # pyright: ignore[reportReturnType]
    await pool.execute("DELETE FROM users")
    await pool.close()
