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

from typing import Annotated, Any

from pydantic import GetCoreSchemaHandler, GetJsonSchemaHandler
from pydantic.json_schema import JsonSchemaValue
from pydantic_core import core_schema

_ETHEREUM_ADDRESS_PATTERN = r"\A(?:0[xX])?[0-9a-fA-F]{40}\z"


class _EthereumAddressValidation:
    """Validate Ethereum addresses entirely in pydantic-core."""

    @classmethod
    def __get_pydantic_core_schema__(
        cls,
        _source_type: Any,
        _handler: GetCoreSchemaHandler,
    ) -> core_schema.CoreSchema:
        return core_schema.chain_schema(
            [
                core_schema.custom_error_schema(
                    core_schema.str_schema(strict=True),
                    custom_error_type="value_error",
                    custom_error_context={
                        "error": ValueError("Value must be of string")
                    },
                ),
                core_schema.custom_error_schema(
                    core_schema.str_schema(
                        pattern=_ETHEREUM_ADDRESS_PATTERN,
                        strict=True,
                    ),
                    custom_error_type="value_error",
                    custom_error_context={
                        "error": ValueError("Invalid ethereum address")
                    },
                ),
            ]
        )

    @classmethod
    def __get_pydantic_json_schema__(
        cls,
        schema: core_schema.CoreSchema,
        handler: GetJsonSchemaHandler,
    ) -> JsonSchemaValue:
        json_schema = handler(schema)
        json_schema.pop("pattern", None)
        return json_schema


############################
# COMMON
############################

EthereumAddress = Annotated[str, _EthereumAddressValidation]
