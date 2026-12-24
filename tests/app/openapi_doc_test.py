"""
Copyright BOOSTRY Co., Ltd.

Licensed under the Apache License, Version 2.0 (the "License");
you may not use this file except in compliance with the License.

You may obtain a copy of the License at
http://www.apache.org/licenses/LICENSE-2.0

Unless required by applicable law or agreed to in writing,
software distributed under the License is distributed on an "AS IS" BASIS,
WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.

See the License for the specific language governing permissions and
limitations under the License.

SPDX-License-Identifier: Apache-2.0
"""

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from ruamel.yaml import YAML


class TestOpenAPIDoc:
    # テスト対象API
    apiurl_base = "/openapi.json"

    ###########################################################################
    # Normal
    ###########################################################################

    # <Normal_1>
    # OpenAPI version and API title
    def test_normal_1(self, client: TestClient):
        # Call API
        apiurl = self.apiurl_base
        resp = client.get(apiurl)

        # Assertion
        assert resp.status_code == 200
        assert resp.json()["openapi"] == "3.1.0"
        assert resp.json()["info"]["title"] == "ibet Wallet API"

    # <Normal_2>
    # Disabled token types and missing tokens have distinct HTTP 404 schemas
    @pytest.mark.parametrize(
        "token_type", ["StraightBond", "Share", "Membership", "Coupon"]
    )
    def test_normal_2(self, client: TestClient, token_type: str):
        # Call API
        schema = client.get(self.apiurl_base).json()

        # Assertion
        operation = schema["paths"][f"/Token/{token_type}/{{token_address}}"]["get"]
        response_schema = operation["responses"]["404"]["content"]["application/json"][
            "schema"
        ]
        assert response_schema["anyOf"] == [
            {"$ref": "#/components/schemas/DataNotExistsErrorResponse"},
            {"$ref": "#/components/schemas/NotSupportedErrorResponse"},
        ]

    # <Normal_3>
    # Validation errors are documented as HTTP 400 rather than HTTP 422
    def test_normal_3(self, client: TestClient):
        # Call API
        schema = client.get(self.apiurl_base).json()

        # Assertion
        for path in schema["paths"].values():
            for operation in path.values():
                assert "422" not in operation["responses"]
                assert operation["description"]
                if "parameters" in operation or "requestBody" in operation:
                    assert "400" in operation["responses"]

    # <Normal_4>
    # Generated YAML matches the OpenAPI response
    def test_normal_4(self, client: TestClient):
        # Prepare data
        document = Path(__file__).resolve().parents[2] / "docs/ibet_wallet_api.yaml"
        with document.open(encoding="utf-8") as source:
            generated_schema = YAML(typ="safe").load(source)

        # Call API
        schema = client.get(self.apiurl_base).json()

        # Assertion
        assert generated_schema == schema

    # <Normal_5>
    # Event argument filter examples are valid JSON objects
    def test_normal_5(self, client: TestClient):
        # Call API
        schema = client.get(self.apiurl_base).json()

        # Assertion
        event_operations = [
            path["get"]
            for url, path in schema["paths"].items()
            if url.startswith("/Events/") and url != "/Events/IbetSecurityTokenDVP"
        ]
        # The DVP endpoint uses Depends(), which does not expose model field examples.
        assert len(event_operations) == 4
        for operation in event_operations:
            filters = next(
                parameter
                for parameter in operation["parameters"]
                if parameter["name"] == "argument_filters"
            )
            for example in filters["schema"]["examples"]:
                assert isinstance(json.loads(example), dict)
