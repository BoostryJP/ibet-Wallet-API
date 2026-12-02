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

from typing import Any

import pytest
from pydantic import TypeAdapter, ValidationError

from app.model.type.base import EthereumAddress

ETHEREUM_ADDRESS_ADAPTER: TypeAdapter[str] = TypeAdapter(EthereumAddress)


@pytest.mark.parametrize(
    "address",
    [
        "0xa787510cd65b0f6cc51dc2e2f61d1320b532db36",
        "0XA787510CD65B0F6CC51DC2E2F61D1320B532DB36",
        "A787510CD65B0F6CC51DC2E2F61D1320B532DB36",
    ],
)
def test_ethereum_address_accepts_existing_text_formats(address: str):
    assert ETHEREUM_ADDRESS_ADAPTER.validate_python(address) == address


@pytest.mark.parametrize(
    ("address", "message"),
    [
        ("invalid", "Value error, Invalid ethereum address"),
        (123, "Value error, Value must be of string"),
        (b"0x" + b"a" * 40, "Value error, Value must be of string"),
    ],
)
def test_ethereum_address_preserves_validation_error(address: Any, message: str):
    with pytest.raises(ValidationError) as exc:
        ETHEREUM_ADDRESS_ADAPTER.validate_python(address)

    error = exc.value.errors(include_url=False)[0]
    assert error["type"] == "value_error"
    assert error["msg"] == message
    context = error.get("ctx")
    assert context is not None
    assert isinstance(context["error"], ValueError)


def test_ethereum_address_preserves_json_schema():
    assert ETHEREUM_ADDRESS_ADAPTER.json_schema() == {"type": "string"}
