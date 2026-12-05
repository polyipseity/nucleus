"""Verify anyio fixture works."""


async def test_anyio_fixture(anyio_backend):
    assert anyio_backend == "asyncio"
