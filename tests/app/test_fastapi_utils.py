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

import asyncio
import json
from collections.abc import AsyncIterator

from app.model.schema.base import ResultSet
from app.utils.fastapi_utils import stream_result_set_response


class TestStreamResultSetResponse:
    @staticmethod
    async def _collect_response(chunks: list[bytes]) -> bytes:
        async def item_chunks() -> AsyncIterator[bytes]:
            for chunk in chunks:
                yield chunk

        return b"".join(
            [
                chunk
                async for chunk in stream_result_set_response(
                    result_set=ResultSet(count=2, offset=0, limit=2, total=5),
                    item_field="items",
                    item_chunks=item_chunks(),
                )
            ]
        )

    def test_normal_streams_response_envelope_and_chunks(self):
        response = asyncio.run(
            self._collect_response([b'{"id":1},{"id":2}', b"", b'{"id":3}'])
        )

        assert json.loads(response) == {
            "meta": {"code": 200, "message": "OK"},
            "data": {
                "result_set": {"count": 2, "offset": 0, "limit": 2, "total": 5},
                "items": [{"id": 1}, {"id": 2}, {"id": 3}],
            },
        }

    def test_normal_streams_empty_item_array(self):
        response = asyncio.run(self._collect_response([]))

        assert json.loads(response)["data"]["items"] == []
