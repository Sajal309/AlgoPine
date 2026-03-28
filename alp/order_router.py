from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from urllib.request import Request

from .config import AppConfig
from .http_utils import json_request
from .models import OrderIntent, OrderRecord


class OrderRoutingError(RuntimeError):
    pass


@dataclass
class DhanOrderRouter:
    config: AppConfig
    access_token: str

    def place_order(self, intent: OrderIntent) -> OrderRecord:
        payload = {
            "dhanClientId": self.config.dhan.client_id,
            "correlationId": intent.correlation_id[:30],
            "transactionType": intent.transaction_type,
            "exchangeSegment": intent.contract.exchange_segment,
            "productType": intent.product_type,
            "orderType": intent.order_type,
            "validity": intent.validity,
            "securityId": intent.contract.security_id,
            "quantity": intent.quantity,
            "disclosedQuantity": 0,
            "price": intent.price,
            "triggerPrice": intent.trigger_price,
            "afterMarketOrder": False,
            "amoTime": "",
            "boProfitValue": "",
            "boStopLossValue": "",
        }
        request = Request(
            f"{self.config.dhan.api_base_url}/orders",
            data=json.dumps(payload).encode("utf-8"),
            method="POST",
            headers={
                "Content-Type": "application/json",
                "access-token": self.access_token,
                "client-id": self.config.dhan.client_id,
            },
        )
        body = json_request(request, timeout=20, dhan_config=self.config.dhan)
        return OrderRecord(
            correlation_id=intent.correlation_id,
            order_id=body["orderId"],
            status=body["orderStatus"],
            transaction_type=intent.transaction_type,
            security_id=intent.contract.security_id,
            exchange_segment=intent.contract.exchange_segment,
            quantity=intent.quantity,
            price=intent.price,
            raw=body,
        )

    def get_order_by_correlation_id(self, correlation_id: str) -> dict:
        request = Request(
            f"{self.config.dhan.api_base_url}/orders/external/{correlation_id}",
            method="GET",
            headers={
                "access-token": self.access_token,
                "client-id": self.config.dhan.client_id,
            },
        )
        return json_request(request, timeout=20, dhan_config=self.config.dhan)


@dataclass(frozen=True)
class PaperOrderRouter:
    def place_order(self, intent: OrderIntent) -> OrderRecord:
        synthetic_id = f"paper-{intent.correlation_id}"
        return OrderRecord(
            correlation_id=intent.correlation_id,
            order_id=synthetic_id,
            status="TRADED",
            transaction_type=intent.transaction_type,
            security_id=intent.contract.security_id,
            exchange_segment=intent.contract.exchange_segment,
            quantity=intent.quantity,
            price=intent.price,
            raw={
                "paper": True,
                "timestamp": datetime.utcnow().isoformat(),
                "remarks": intent.remarks,
            },
        )
