from datetime import date
from decimal import Decimal

import httpx
import pytest
from fastapi.testclient import TestClient

from invoice_desk.adapters.erp import HttpErp
from invoice_desk.application.ports import TemporaryFailure
from invoice_desk.domain.models import ErpData, POLine, PurchaseOrder, Receipt, Supplier
from mock_erp.app import create_app
from mock_erp.chaos import ChaosConfig

ACME = Supplier(supplier_id="SUP-01", name="Acme Valves")
ORDER = PurchaseOrder(
    po_number="PO-1",
    supplier_id="SUP-01",
    issued_on=date(2026, 5, 1),
    lines=(POLine(sku="V-20", description="Valve", quantity=2, unit_price=Decimal("23.50")),),
)


class FakeServer:
    """Answers with the given responses in turn and records what was asked."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.requests = []
        self.waits = []

    def __call__(self, request):
        self.requests.append(request)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    def erp(self):
        client = httpx.Client(base_url="http://erp", transport=httpx.MockTransport(self))
        return HttpErp(client, sleep=self.waits.append)


def busy(**headers):
    return httpx.Response(503, headers={key.replace("_", "-"): v for key, v in headers.items()})


def order_response():
    return httpx.Response(200, text=ORDER.model_dump_json())


@pytest.mark.parametrize(
    "failure", [busy(), httpx.Response(500), httpx.ReadTimeout("slow"), httpx.ConnectError("down")]
)
def test_a_passing_failure_is_retried(failure):
    server = FakeServer(failure, order_response())
    assert server.erp().purchase_order("PO-1") == ORDER
    assert len(server.requests) == 2


def test_a_lasting_failure_is_reported_as_temporary():
    server = FakeServer(*[busy() for _ in range(4)])
    with pytest.raises(TemporaryFailure):
        server.erp().purchase_order("PO-1")
    assert len(server.requests) == 4
    assert len(server.waits) == 3


@pytest.mark.parametrize(("asked", "waited"), [("2", 2), ("60", 5), ("soon", 0.5), ("-3", 0.5)])
def test_the_server_can_ask_for_a_short_wait(asked, waited):
    server = FakeServer(busy(retry_after=asked), order_response())
    server.erp().purchase_order("PO-1")
    assert server.waits == [waited]


def test_a_missing_order_is_none_without_retries():
    server = FakeServer(httpx.Response(404))
    assert server.erp().purchase_order("PO-9") is None
    assert len(server.requests) == 1


def test_other_client_errors_are_not_hidden():
    server = FakeServer(httpx.Response(400))
    with pytest.raises(httpx.HTTPStatusError):
        server.erp().purchase_order("PO-1")
    assert len(server.requests) == 1


def test_an_order_number_cannot_change_the_route():
    server = FakeServer(httpx.Response(404))
    server.erp().purchase_order("PO-1/receipts?x=1")
    assert server.requests[0].url.raw_path == b"/purchase-orders/PO-1%2Freceipts%3Fx%3D1"


def test_two_suppliers_with_one_name_are_never_chosen_between():
    body = [ACME.model_dump(), {"supplier_id": "SUP-02", "name": "Acme Valves"}]
    with pytest.raises(LookupError, match="Acme Valves"):
        FakeServer(httpx.Response(200, json=body)).erp().find_supplier("Acme Valves")


@pytest.fixture
def real_erp(tmp_path):
    receipt = Receipt(receipt_id="GR-1", po_number="PO-1", received_on=date(2026, 5, 9), lines=())
    data = ErpData(
        suppliers=(ACME,),
        contracts=(),
        purchase_orders=(ORDER,),
        receipts=(receipt,),
        posted_invoices=(),
        emails=(),
    )
    path = tmp_path / "erp.json"
    path.write_text(data.model_dump_json(), encoding="utf-8")
    flaky = ChaosConfig(error_rate=0.3, seed=1)
    with TestClient(create_app(path, flaky), base_url="http://erp") as client:
        yield HttpErp(client, attempts=20, sleep=lambda _: None), receipt


def test_the_client_and_the_mock_erp_agree(real_erp):
    erp, receipt = real_erp
    for _ in range(5):
        assert erp.find_supplier("acme valves") == ACME
        assert erp.find_supplier("Nobody & Sons") is None
        assert erp.purchase_order("PO-1") == ORDER
        assert erp.purchase_order("PO-2") is None
        assert erp.receipts("PO-1") == (receipt,)
        assert erp.posted_invoices("SUP-01") == ()
