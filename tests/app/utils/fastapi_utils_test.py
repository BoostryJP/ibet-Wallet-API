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

import pytest

from app.model.schema.base import ResultSet
from app.utils.fastapi_utils import stream_result_set_response


async def _item_chunks(chunks: list[bytes]) -> AsyncIterator[bytes]:
    for chunk in chunks:
        yield chunk


@pytest.mark.asyncio
async def test_stream_result_set_response():
    response = b"".join(
        [
            chunk
            async for chunk in stream_result_set_response(
                result_set=ResultSet(count=2, offset=0, limit=2, total=5),
                item_field="items",
                item_chunks=_item_chunks([b'{"id":1},{"id":2}', b"", b'{"id":3}']),
            )
        ]
    )

    assert json.loads(response) == {
        "meta": {"code": 200, "message": "OK"},
        "data": {
            "result_set": {"count": 2, "offset": 0, "limit": 2, "total": 5},
            "items": [{"id": 1}, {"id": 2}, {"id": 3}],
        },
    }


@pytest.mark.asyncio
async def test_stream_result_set_response_with_empty_items():
    response = b"".join(
        [
            chunk
            async for chunk in stream_result_set_response(
                result_set=ResultSet(count=0, offset=0, limit=10, total=0),
                item_field="items",
                item_chunks=_item_chunks([]),
            )
        ]
    )

    assert json.loads(response) == {
        "meta": {"code": 200, "message": "OK"},
        "data": {
            "result_set": {"count": 0, "offset": 0, "limit": 10, "total": 0},
            "items": [],
        },
    }
