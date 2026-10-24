"""Bulk import: many units of one product in one request.

A batch is all or nothing. Whatever is refused or fails must leave no device
row and no broker login behind, because a login without a device (or a
device without a login) is a unit nobody can use or clean up.
"""
from app.core.broker import BrokerError
from app.modules.devices import router as devices_router
from app.modules.devices.schemas import IMPORT_BATCH_MAX


def make_product(client, headers, name="Smart Light"):
    response = client.post("/products", headers=headers, json={"name": name, "category": "switch"})
    assert response.status_code == 201
    return response.json()["id"]


def import_names(client, headers, product_id, names):
    return client.post("/devices/import", headers=headers, json={"product_id": product_id, "names": names})


def device_names(client, headers, product_id):
    return [d["name"] for d in client.get("/devices", headers=headers, params={"product_id": product_id}).json()]


def test_a_batch_creates_every_device_with_its_own_secret(client, account, fake_broker):
    headers = account()["headers"]
    product_id = make_product(client, headers)

    response = import_names(client, headers, product_id, ["Light 1", "  Light   2 ", "Light 3"])

    assert response.status_code == 201
    devices = response.json()["devices"]
    assert [d["name"] for d in devices] == ["Light 1", "Light 2", "Light 3"]
    assert len({d["secret"] for d in devices}) == 3
    assert sorted(device_names(client, headers, product_id)) == ["Light 1", "Light 2", "Light 3"]
    assert [c for c in fake_broker if c[0] == "create"] == [("create", d["id"]) for d in devices]


def test_the_new_secrets_actually_work(client, account, db_session):
    from app.core.security import verify_device_secret
    from app.models.device import Device

    headers = account()["headers"]
    product_id = make_product(client, headers)
    imported = import_names(client, headers, product_id, ["Light 1"]).json()["devices"][0]

    device = db_session.get(Device, imported["id"])
    assert verify_device_secret(imported["secret"], device.hashed_secret)
    assert not verify_device_secret("wrong", device.hashed_secret)


def test_devices_take_the_products_category(client, account):
    headers = account()["headers"]
    product_id = make_product(client, headers)
    device_id = import_names(client, headers, product_id, ["Light 1"]).json()["devices"][0]["id"]

    assert client.get(f"/devices/{device_id}", headers=headers).json()["category"] == "switch"


def assert_nothing_created(client, headers, product_id, fake_broker, logins_before):
    assert device_names(client, headers, product_id) == []
    assert len(fake_broker) == logins_before


def test_a_name_twice_in_the_file_refuses_the_whole_batch(client, account, fake_broker):
    headers = account()["headers"]
    product_id = make_product(client, headers)
    before = len(fake_broker)

    response = import_names(client, headers, product_id, ["Light 1", "Light 2", "LIGHT  1"])

    assert response.status_code == 422
    assert "twice" in response.json()["detail"]
    assert_nothing_created(client, headers, product_id, fake_broker, before)


def test_a_name_that_already_exists_refuses_the_whole_batch(client, account, fake_broker):
    headers = account()["headers"]
    product_id = make_product(client, headers)
    other_product = make_product(client, headers, "Other")
    assert import_names(client, headers, other_product, ["Light 2"]).status_code == 201
    before = len(fake_broker)

    response = import_names(client, headers, product_id, ["Light 1", "light 2"])

    assert response.status_code == 422
    assert '"Light 2" already exists' in response.json()["detail"]
    assert_nothing_created(client, headers, product_id, fake_broker, before)


def test_a_blank_or_huge_name_is_refused(client, account, fake_broker):
    headers = account()["headers"]
    product_id = make_product(client, headers)
    before = len(fake_broker)

    response = import_names(client, headers, product_id, ["Light 1", "   ", "x" * 101])

    assert response.status_code == 422
    detail = response.json()["detail"]
    assert "Row 2 has no name" in detail and "Row 3 is longer" in detail
    assert_nothing_created(client, headers, product_id, fake_broker, before)


def test_another_companys_names_do_not_count(client, account):
    first, second = account()["headers"], account()["headers"]
    assert import_names(client, first, make_product(client, first), ["Light 1"]).status_code == 201

    assert import_names(client, second, make_product(client, second), ["Light 1"]).status_code == 201


def test_another_companys_product_is_not_found(client, account, fake_broker):
    owner, stranger = account()["headers"], account()["headers"]
    product_id = make_product(client, owner)
    before = len(fake_broker)

    assert import_names(client, stranger, product_id, ["Sneaky 1"]).status_code == 404
    assert device_names(client, owner, product_id) == []
    assert len(fake_broker) == before


def test_batch_size_is_limited(client, account):
    headers = account()["headers"]
    product_id = make_product(client, headers)
    too_many = [f"Light {n}" for n in range(IMPORT_BATCH_MAX + 1)]

    assert import_names(client, headers, product_id, too_many).status_code == 422
    assert import_names(client, headers, product_id, []).status_code == 422


def test_an_unreachable_broker_creates_nothing(client, account, fake_broker, monkeypatch):
    headers = account()["headers"]
    product_id = make_product(client, headers)
    before = len(fake_broker)

    def unreachable():
        raise BrokerError("not configured")

    monkeypatch.setattr(devices_router, "open_broker_session", unreachable)

    assert import_names(client, headers, product_id, ["Light 1"]).status_code == 502
    assert_nothing_created(client, headers, product_id, fake_broker, before)


def test_a_broker_failure_midway_leaves_nothing_behind(client, account, fake_broker, monkeypatch):
    headers = account()["headers"]
    product_id = make_product(client, headers)
    logins: list[str] = []
    deleted: list[str] = []

    def create(device_id, secret, client=None):
        if len(logins) == 2:
            raise BrokerError("broker went away")
        logins.append(device_id)

    monkeypatch.setattr(devices_router, "create_device_login", create)
    monkeypatch.setattr(devices_router, "delete_device_login", deleted.append)

    response = import_names(client, headers, product_id, ["Light 1", "Light 2", "Light 3", "Light 4"])

    assert response.status_code == 502
    assert device_names(client, headers, product_id) == []
    # The two logins made before the failure are removed again.
    assert sorted(deleted) == sorted(logins)
    assert len(logins) == 2
