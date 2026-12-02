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

from unittest import mock

import pytest
from pydantic import TypeAdapter, ValidationError

from app.model.type import EthereumAddress
from app.validator import _is_ethereum_address


class TestEthereumAddressValidator:
    def test_normal_reuses_cached_validation(self):
        address = "0xa787510cd65b0f6cc51DC2E2f61d1320b532Db36"
        adapter = TypeAdapter(EthereumAddress)
        _is_ethereum_address.cache_clear()

        try:
            with mock.patch(
                "app.validator.Web3.is_address", return_value=True
            ) as check:
                assert adapter.validate_python(address) == address
                assert adapter.validate_python(address) == address
        finally:
            _is_ethereum_address.cache_clear()

        check.assert_called_once_with(address)

    def test_error_preserves_invalid_address_error(self):
        adapter = TypeAdapter(EthereumAddress)

        with pytest.raises(ValidationError) as exc_info:
            adapter.validate_python("0xinvalid")

        assert exc_info.value.errors(include_url=False)[0]["msg"] == (
            "Value error, Invalid ethereum address"
        )

    def test_error_preserves_non_string_error(self):
        adapter = TypeAdapter(EthereumAddress)

        with pytest.raises(ValidationError) as exc_info:
            adapter.validate_python(123)

        assert exc_info.value.errors(include_url=False)[0]["msg"] == (
            "Value error, Value must be of string"
        )
