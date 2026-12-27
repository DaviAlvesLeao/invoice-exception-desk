import subprocess
import sys

import pytest
from fastapi.testclient import TestClient

from invoice_desk.domain.models import Contract, Email, PostedInvoice, PurchaseOrder, Receipt
from mock_erp.app import create_app
from mock_erp.chaos import ChaosConfig


@pytest.fixture
def client(data_path):
    return TestClient(create_app(data_path, ChaosConfig()))


def test_health(client):
    response = client.get("/health")
    assert (response.status_code, response.json()) == (200, {"status": "ok"})


def test_supplier_lookup_ignores_case(client):
    found = client.get("/suppliers", params={"name": "ACME valves"}).json()
    assert found == [{"supplier_id": "SUP-01", "name": "Acme Valves"}]
    assert client.get("/suppliers", params={"name": "Acme"}).json() == []


def test_documents_come_back_unchanged(client, erp_data):
    contract = client.get("/suppliers/SUP-01/contract")
    assert Contract.model_validate_json(contract.content) == erp_data.contracts[0]
    order = client.get("/purchase-orders/PO-1")
    assert PurchaseOrder.model_validate_json(order.content) == erp_data.purchase_orders[0]
    [receipt] = client.get("/purchase-orders/PO-1/receipts").json()
    assert Receipt.model_validate(receipt) == erp_data.receipts[0]
    [posted] = client.get("/suppliers/SUP-01/invoices").json()
    assert PostedInvoice.model_validate(posted) == erp_data.posted_invoices[0]
    email = client.get("/emails/EML-1")
    assert Email.model_validate_json(email.content) == erp_data.emails[0]


def test_money_is_sent_as_a_string(client):
    assert client.get("/purchase-orders/PO-1").json()["lines"][0]["unit_price"] == "10.00"


def test_order_without_deliveries_has_no_receipts(client):
    response = client.get("/purchase-orders/PO-2/receipts")
    assert (response.status_code, response.json()) == (200, [])


@pytest.mark.parametrize(
    "path",
    [
        "/purchase-orders/PO-404",
        "/purchase-orders/PO-404/receipts",
        "/suppliers/SUP-99/contract",
        "/suppliers/SUP-02/contract",
        "/suppliers/SUP-99/invoices",
        "/suppliers/SUP-99/emails?q=price",
        "/emails/EML-404",
    ],
)
def test_missing_documents_give_a_clear_404(client, path):
    response = client.get(path)
    assert response.status_code == 404
    assert "not found" in response.json()["detail"]


def test_email_search_ranks_by_terms_then_by_newest(client):
    found = client.get("/suppliers/SUP-01/emails", params={"q": "PRICE po-1"}).json()
    assert [email["email_id"] for email in found] == ["EML-1", "EML-3", "EML-2"]
    assert "body" not in found[0]
    assert found[0]["subject"] == "Price of AV-1000"


def test_email_search_respects_the_limit_and_the_supplier(client):
    limited = client.get("/suppliers/SUP-01/emails", params={"q": "po-1", "limit": 1}).json()
    assert [email["email_id"] for email in limited] == ["EML-3"]
    other = client.get("/suppliers/SUP-02/emails", params={"q": "po-1"}).json()
    assert [email["email_id"] for email in other] == ["EML-4"]
    assert client.get("/suppliers/SUP-01/emails", params={"q": "zebra"}).json() == []


@pytest.mark.parametrize("query", ["", "?q=", "?q=%20%20", "?q=price&limit=0"])
def test_empty_email_search_is_refused(client, query):
    assert client.get(f"/suppliers/SUP-01/emails{query}").status_code == 422


def test_the_erp_is_read_only(client):
    assert client.post("/purchase-orders/PO-1").status_code == 405


def test_missing_data_file_is_explained(tmp_path):
    with pytest.raises(FileNotFoundError, match="make data"):
        create_app(tmp_path / "erp.json", ChaosConfig())


def test_erp_does_not_depend_on_the_generator():
    code = "import sys, mock_erp.app; sys.exit('datagen' in sys.modules)"
    assert subprocess.run([sys.executable, "-c", code], check=False).returncode == 0
