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
from collections.abc import AsyncIterator
from typing import Any

from app.model.schema.base import ResultSet, Success200MetaModel


def json_response(content: dict[str, Any] | list[Any]):
    return content


async def stream_result_set_response(
    result_set: ResultSet,
    item_field: str,
    item_chunks: AsyncIterator[bytes],
) -> AsyncIterator[bytes]:
    """Serialize a paginated response while streaming its item array."""
    meta = Success200MetaModel(code=200, message="OK").model_dump_json().encode()
    result_set_json = result_set.model_dump_json().encode()
    item_field_json = json.dumps(item_field, ensure_ascii=False).encode()

    yield (
        b'{"meta":'
        + meta
        + b',"data":{"result_set":'
        + result_set_json
        + b","
        + item_field_json
        + b":["
    )

    first_chunk = True
    async for chunk in item_chunks:
        if not chunk:
            continue
        if not first_chunk:
            yield b","
        first_chunk = False
        yield chunk

    yield b"]}}"
