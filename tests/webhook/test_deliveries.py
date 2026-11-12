from webhook.deliveries import DeliveryLog


async def test_a_new_delivery_is_not_seen_before():
    async with DeliveryLog.open(":memory:") as log:
        assert await log.seen("delivery-1") is False


async def test_the_same_delivery_is_seen_the_second_time():
    async with DeliveryLog.open(":memory:") as log:
        await log.seen("delivery-1")

        assert await log.seen("delivery-1") is True


async def test_different_deliveries_do_not_collide():
    async with DeliveryLog.open(":memory:") as log:
        assert await log.seen("delivery-1") is False
        assert await log.seen("delivery-2") is False
        assert await log.seen("delivery-1") is True


async def test_a_recorded_delivery_survives_reopening_the_file(tmp_path):
    path = tmp_path / "deliveries.sqlite3"

    async with DeliveryLog.open(str(path)) as log:
        await log.seen("delivery-1")

    async with DeliveryLog.open(str(path)) as reopened:
        assert await reopened.seen("delivery-1") is True


async def test_repeated_checks_stay_seen():
    async with DeliveryLog.open(":memory:") as log:
        await log.seen("delivery-1")

        assert [await log.seen("delivery-1") for _ in range(3)] == [True, True, True]


async def test_opening_the_log_creates_its_parent_directory(tmp_path):
    path = tmp_path / "nested" / "dir" / "deliveries.sqlite3"

    async with DeliveryLog.open(str(path)) as log:
        assert await log.seen("delivery-1") is False

    assert path.exists()
