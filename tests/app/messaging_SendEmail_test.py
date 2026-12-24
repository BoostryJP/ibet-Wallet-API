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

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.model.db import Mail, MailStatus


class TestSendEmail:
    # Target API endpoint
    api_url = "/Mail"

    ####################################################################
    # Normal
    ####################################################################

    # Normal_1_1
    def test_normal_1_1(self, client: TestClient, session: Session):
        params = {
            "to_emails": ["t" * 80 + "@example.com"],
            "subject": "Test email",
            "text_content": "text content",
            "html_content": "<p>html content</p>",
        }
        resp = client.post(self.api_url, json=params)

        # Assertion
        assert resp.status_code == 200
        assert resp.json() == {"meta": {"code": 200, "message": "OK"}, "data": {}}

        mail_list = session.scalars(select(Mail)).all()
        assert len(mail_list) == 1

        mail = mail_list[0]
        assert mail.id == 1
        assert mail.to_email == "t" * 80 + "@example.com"
        assert mail.subject == "Test email"
        assert mail.text_content == "text content"
        assert mail.html_content == "<p>html content</p>"

    # Normal_1_2
    # content is None
    def test_normal_1_2(self, client: TestClient, session: Session):
        params = {"to_emails": ["test@example.com"], "subject": "Test email"}
        resp = client.post(self.api_url, json=params)

        # Assertion
        assert resp.status_code == 200
        assert resp.json() == {"meta": {"code": 200, "message": "OK"}, "data": {}}

        mail_list = session.scalars(select(Mail)).all()
        assert len(mail_list) == 1

        mail = mail_list[0]
        assert mail.id == 1
        assert mail.to_email == "test@example.com"
        assert mail.subject == "Test email"
        assert mail.text_content == ""
        assert mail.html_content == ""
        assert mail.file_name is None
        assert mail.file_content is None

    # Normal_1_3
    # file is attached
    def test_normal_1_3(self, client: TestClient, session: Session):
        params = {
            "to_emails": ["test@example.com"],
            "subject": "Test email",
            "text_content": "text content",
            "html_content": "<p>html content</p>",
            "file_name": "test_data.pdf",
            "file_content": "JVBERi0xLjMNCiXi48/TDQoNCjEgMCBvYmoNCjw8DQovVHlwZSAvQ2F0YWxvZw0KL091dGxpbmVzIDIgMCBSDQovUGFnZXMgMyAwIFINCj4+DQplbmRvYmoNCg0KMiAwIG9iag0KPDwNCi9UeXBlIC9PdXRsaW5lcw0KL0NvdW50IDANCj4+DQplbmRvYmoNCg0KMyAwIG9iag0KPDwNCi9UeXBlIC9QYWdlcw0KL0NvdW50IDINCi9LaWRzIFsgNCAwIFIgNiAwIFIgXSANCj4+DQplbmRvYmoNCg0KNCAwIG9iag0KPDwNCi9UeXBlIC9QYWdlDQovUGFyZW50IDMgMCBSDQovUmVzb3VyY2VzIDw8DQovRm9udCA8PA0KL0YxIDkgMCBSIA0KPj4NCi9Qcm9jU2V0IDggMCBSDQo+Pg0KL01lZGlhQm94IFswIDAgNjEyLjAwMDAgNzkyLjAwMDBdDQovQ29udGVudHMgNSAwIFINCj4+DQplbmRvYmoNCg0KNSAwIG9iag0KPDwgL0xlbmd0aCAxMDc0ID4+DQpzdHJlYW0NCjIgSg0KQlQNCjAgMCAwIHJnDQovRjEgMDAyNyBUZg0KNTcuMzc1MCA3MjIuMjgwMCBUZA0KKCBBIFNpbXBsZSBQREYgRmlsZSApIFRqDQpFVA0KQlQNCi9GMSAwMDEwIFRmDQo2OS4yNTAwIDY4OC42MDgwIFRkDQooIFRoaXMgaXMgYSBzbWFsbCBkZW1vbnN0cmF0aW9uIC5wZGYgZmlsZSAtICkgVGoNCkVUDQpCVA0KL0YxIDAwMTAgVGYNCjY5LjI1MDAgNjY0LjcwNDAgVGQNCigganVzdCBmb3IgdXNlIGluIHRoZSBWaXJ0dWFsIE1lY2hhbmljcyB0dXRvcmlhbHMuIE1vcmUgdGV4dC4gQW5kIG1vcmUgKSBUag0KRVQNCkJUDQovRjEgMDAxMCBUZg0KNjkuMjUwMCA2NTIuNzUyMCBUZA0KKCB0ZXh0LiBBbmQgbW9yZSB0ZXh0LiBBbmQgbW9yZSB0ZXh0LiBBbmQgbW9yZSB0ZXh0LiApIFRqDQpFVA0KQlQNCi9GMSAwMDEwIFRmDQo2OS4yNTAwIDYyOC44NDgwIFRkDQooIEFuZCBtb3JlIHRleHQuIEFuZCBtb3JlIHRleHQuIEFuZCBtb3JlIHRleHQuIEFuZCBtb3JlIHRleHQuIEFuZCBtb3JlICkgVGoNCkVUDQpCVA0KL0YxIDAwMTAgVGYNCjY5LjI1MDAgNjE2Ljg5NjAgVGQNCiggdGV4dC4gQW5kIG1vcmUgdGV4dC4gQm9yaW5nLCB6enp6ei4gQW5kIG1vcmUgdGV4dC4gQW5kIG1vcmUgdGV4dC4gQW5kICkgVGoNCkVUDQpCVA0KL0YxIDAwMTAgVGYNCjY5LjI1MDAgNjA0Ljk0NDAgVGQNCiggbW9yZSB0ZXh0LiBBbmQgbW9yZSB0ZXh0LiBBbmQgbW9yZSB0ZXh0LiBBbmQgbW9yZSB0ZXh0LiBBbmQgbW9yZSB0ZXh0LiApIFRqDQpFVA0KQlQNCi9GMSAwMDEwIFRmDQo2OS4yNTAwIDU5Mi45OTIwIFRkDQooIEFuZCBtb3JlIHRleHQuIEFuZCBtb3JlIHRleHQuICkgVGoNCkVUDQpCVA0KL0YxIDAwMTAgVGYNCjY5LjI1MDAgNTY5LjA4ODAgVGQNCiggQW5kIG1vcmUgdGV4dC4gQW5kIG1vcmUgdGV4dC4gQW5kIG1vcmUgdGV4dC4gQW5kIG1vcmUgdGV4dC4gQW5kIG1vcmUgKSBUag0KRVQNCkJUDQovRjEgMDAxMCBUZg0KNjkuMjUwMCA1NTcuMTM2MCBUZA0KKCB0ZXh0LiBBbmQgbW9yZSB0ZXh0LiBBbmQgbW9yZSB0ZXh0LiBFdmVuIG1vcmUuIENvbnRpbnVlZCBvbiBwYWdlIDIgLi4uKSBUag0KRVQNCmVuZHN0cmVhbQ0KZW5kb2JqDQoNCjYgMCBvYmoNCjw8DQovVHlwZSAvUGFnZQ0KL1BhcmVudCAzIDAgUg0KL1Jlc291cmNlcyA8PA0KL0ZvbnQgPDwNCi9GMSA5IDAgUiANCj4+DQovUHJvY1NldCA4IDAgUg0KPj4NCi9NZWRpYUJveCBbMCAwIDYxMi4wMDAwIDc5Mi4wMDAwXQ0KL0NvbnRlbnRzIDcgMCBSDQo+Pg0KZW5kb2JqDQoNCjcgMCBvYmoNCjw8IC9MZW5ndGggNjc2ID4+DQpzdHJlYW0NCjIgSg0KQlQNCjAgMCAwIHJnDQovRjEgMDAyNyBUZg0KNTcuMzc1MCA3MjIuMjgwMCBUZA0KKCBTaW1wbGUgUERGIEZpbGUgMiApIFRqDQpFVA0KQlQNCi9GMSAwMDEwIFRmDQo2OS4yNTAwIDY4OC42MDgwIFRkDQooIC4uLmNvbnRpbnVlZCBmcm9tIHBhZ2UgMS4gWWV0IG1vcmUgdGV4dC4gQW5kIG1vcmUgdGV4dC4gQW5kIG1vcmUgdGV4dC4gKSBUag0KRVQNCkJUDQovRjEgMDAxMCBUZg0KNjkuMjUwMCA2NzYuNjU2MCBUZA0KKCBBbmQgbW9yZSB0ZXh0LiBBbmQgbW9yZSB0ZXh0LiBBbmQgbW9yZSB0ZXh0LiBBbmQgbW9yZSB0ZXh0LiBBbmQgbW9yZSApIFRqDQpFVA0KQlQNCi9GMSAwMDEwIFRmDQo2OS4yNTAwIDY2NC43MDQwIFRkDQooIHRleHQuIE9oLCBob3cgYm9yaW5nIHR5cGluZyB0aGlzIHN0dWZmLiBCdXQgbm90IGFzIGJvcmluZyBhcyB3YXRjaGluZyApIFRqDQpFVA0KQlQNCi9GMSAwMDEwIFRmDQo2OS4yNTAwIDY1Mi43NTIwIFRkDQooIHBhaW50IGRyeS4gQW5kIG1vcmUgdGV4dC4gQW5kIG1vcmUgdGV4dC4gQW5kIG1vcmUgdGV4dC4gQW5kIG1vcmUgdGV4dC4gKSBUag0KRVQNCkJUDQovRjEgMDAxMCBUZg0KNjkuMjUwMCA2NDAuODAwMCBUZA0KKCBCb3JpbmcuICBNb3JlLCBhIGxpdHRsZSBtb3JlIHRleHQuIFRoZSBlbmQsIGFuZCBqdXN0IGFzIHdlbGwuICkgVGoNCkVUDQplbmRzdHJlYW0NCmVuZG9iag0KDQo4IDAgb2JqDQpbL1BERiAvVGV4dF0NCmVuZG9iag0KDQo5IDAgb2JqDQo8PA0KL1R5cGUgL0ZvbnQNCi9TdWJ0eXBlIC9UeXBlMQ0KL05hbWUgL0YxDQovQmFzZUZvbnQgL0hlbHZldGljYQ0KL0VuY29kaW5nIC9XaW5BbnNpRW5jb2RpbmcNCj4+DQplbmRvYmoNCg0KMTAgMCBvYmoNCjw8DQovQ3JlYXRvciAoUmF2ZSBcKGh0dHA6Ly93d3cubmV2cm9uYS5jb20vcmF2ZVwpKQ0KL1Byb2R1Y2VyIChOZXZyb25hIERlc2lnbnMpDQovQ3JlYXRpb25EYXRlIChEOjIwMDYwMzAxMDcyODI2KQ0KPj4NCmVuZG9iag0KDQp4cmVmDQowIDExDQowMDAwMDAwMDAwIDY1NTM1IGYNCjAwMDAwMDAwMTkgMDAwMDAgbg0KMDAwMDAwMDA5MyAwMDAwMCBuDQowMDAwMDAwMTQ3IDAwMDAwIG4NCjAwMDAwMDAyMjIgMDAwMDAgbg0KMDAwMDAwMDM5MCAwMDAwMCBuDQowMDAwMDAxNTIyIDAwMDAwIG4NCjAwMDAwMDE2OTAgMDAwMDAgbg0KMDAwMDAwMjQyMyAwMDAwMCBuDQowMDAwMDAyNDU2IDAwMDAwIG4NCjAwMDAwMDI1NzQgMDAwMDAgbg0KDQp0cmFpbGVyDQo8PA0KL1NpemUgMTENCi9Sb290IDEgMCBSDQovSW5mbyAxMCAwIFINCj4+DQoNCnN0YXJ0eHJlZg0KMjcxNA0KJSVFT0YNCg==",
        }
        resp = client.post(self.api_url, json=params)

        # Assertion
        assert resp.status_code == 200
        assert resp.json() == {"meta": {"code": 200, "message": "OK"}, "data": {}}

        mail_list = session.scalars(select(Mail)).all()
        assert len(mail_list) == 1

        mail = mail_list[0]
        assert mail.id == 1
        assert mail.to_email == "test@example.com"
        assert mail.subject == "Test email"
        assert mail.text_content == "text content"
        assert mail.html_content == "<p>html content</p>"
        assert mail.file_name == "test_data.pdf"
        assert (
            mail.file_content
            == b"JVBERi0xLjMNCiXi48/TDQoNCjEgMCBvYmoNCjw8DQovVHlwZSAvQ2F0YWxvZw0KL091dGxpbmVzIDIgMCBSDQovUGFnZXMgMyAwIFINCj4+DQplbmRvYmoNCg0KMiAwIG9iag0KPDwNCi9UeXBlIC9PdXRsaW5lcw0KL0NvdW50IDANCj4+DQplbmRvYmoNCg0KMyAwIG9iag0KPDwNCi9UeXBlIC9QYWdlcw0KL0NvdW50IDINCi9LaWRzIFsgNCAwIFIgNiAwIFIgXSANCj4+DQplbmRvYmoNCg0KNCAwIG9iag0KPDwNCi9UeXBlIC9QYWdlDQovUGFyZW50IDMgMCBSDQovUmVzb3VyY2VzIDw8DQovRm9udCA8PA0KL0YxIDkgMCBSIA0KPj4NCi9Qcm9jU2V0IDggMCBSDQo+Pg0KL01lZGlhQm94IFswIDAgNjEyLjAwMDAgNzkyLjAwMDBdDQovQ29udGVudHMgNSAwIFINCj4+DQplbmRvYmoNCg0KNSAwIG9iag0KPDwgL0xlbmd0aCAxMDc0ID4+DQpzdHJlYW0NCjIgSg0KQlQNCjAgMCAwIHJnDQovRjEgMDAyNyBUZg0KNTcuMzc1MCA3MjIuMjgwMCBUZA0KKCBBIFNpbXBsZSBQREYgRmlsZSApIFRqDQpFVA0KQlQNCi9GMSAwMDEwIFRmDQo2OS4yNTAwIDY4OC42MDgwIFRkDQooIFRoaXMgaXMgYSBzbWFsbCBkZW1vbnN0cmF0aW9uIC5wZGYgZmlsZSAtICkgVGoNCkVUDQpCVA0KL0YxIDAwMTAgVGYNCjY5LjI1MDAgNjY0LjcwNDAgVGQNCigganVzdCBmb3IgdXNlIGluIHRoZSBWaXJ0dWFsIE1lY2hhbmljcyB0dXRvcmlhbHMuIE1vcmUgdGV4dC4gQW5kIG1vcmUgKSBUag0KRVQNCkJUDQovRjEgMDAxMCBUZg0KNjkuMjUwMCA2NTIuNzUyMCBUZA0KKCB0ZXh0LiBBbmQgbW9yZSB0ZXh0LiBBbmQgbW9yZSB0ZXh0LiBBbmQgbW9yZSB0ZXh0LiApIFRqDQpFVA0KQlQNCi9GMSAwMDEwIFRmDQo2OS4yNTAwIDYyOC44NDgwIFRkDQooIEFuZCBtb3JlIHRleHQuIEFuZCBtb3JlIHRleHQuIEFuZCBtb3JlIHRleHQuIEFuZCBtb3JlIHRleHQuIEFuZCBtb3JlICkgVGoNCkVUDQpCVA0KL0YxIDAwMTAgVGYNCjY5LjI1MDAgNjE2Ljg5NjAgVGQNCiggdGV4dC4gQW5kIG1vcmUgdGV4dC4gQm9yaW5nLCB6enp6ei4gQW5kIG1vcmUgdGV4dC4gQW5kIG1vcmUgdGV4dC4gQW5kICkgVGoNCkVUDQpCVA0KL0YxIDAwMTAgVGYNCjY5LjI1MDAgNjA0Ljk0NDAgVGQNCiggbW9yZSB0ZXh0LiBBbmQgbW9yZSB0ZXh0LiBBbmQgbW9yZSB0ZXh0LiBBbmQgbW9yZSB0ZXh0LiBBbmQgbW9yZSB0ZXh0LiApIFRqDQpFVA0KQlQNCi9GMSAwMDEwIFRmDQo2OS4yNTAwIDU5Mi45OTIwIFRkDQooIEFuZCBtb3JlIHRleHQuIEFuZCBtb3JlIHRleHQuICkgVGoNCkVUDQpCVA0KL0YxIDAwMTAgVGYNCjY5LjI1MDAgNTY5LjA4ODAgVGQNCiggQW5kIG1vcmUgdGV4dC4gQW5kIG1vcmUgdGV4dC4gQW5kIG1vcmUgdGV4dC4gQW5kIG1vcmUgdGV4dC4gQW5kIG1vcmUgKSBUag0KRVQNCkJUDQovRjEgMDAxMCBUZg0KNjkuMjUwMCA1NTcuMTM2MCBUZA0KKCB0ZXh0LiBBbmQgbW9yZSB0ZXh0LiBBbmQgbW9yZSB0ZXh0LiBFdmVuIG1vcmUuIENvbnRpbnVlZCBvbiBwYWdlIDIgLi4uKSBUag0KRVQNCmVuZHN0cmVhbQ0KZW5kb2JqDQoNCjYgMCBvYmoNCjw8DQovVHlwZSAvUGFnZQ0KL1BhcmVudCAzIDAgUg0KL1Jlc291cmNlcyA8PA0KL0ZvbnQgPDwNCi9GMSA5IDAgUiANCj4+DQovUHJvY1NldCA4IDAgUg0KPj4NCi9NZWRpYUJveCBbMCAwIDYxMi4wMDAwIDc5Mi4wMDAwXQ0KL0NvbnRlbnRzIDcgMCBSDQo+Pg0KZW5kb2JqDQoNCjcgMCBvYmoNCjw8IC9MZW5ndGggNjc2ID4+DQpzdHJlYW0NCjIgSg0KQlQNCjAgMCAwIHJnDQovRjEgMDAyNyBUZg0KNTcuMzc1MCA3MjIuMjgwMCBUZA0KKCBTaW1wbGUgUERGIEZpbGUgMiApIFRqDQpFVA0KQlQNCi9GMSAwMDEwIFRmDQo2OS4yNTAwIDY4OC42MDgwIFRkDQooIC4uLmNvbnRpbnVlZCBmcm9tIHBhZ2UgMS4gWWV0IG1vcmUgdGV4dC4gQW5kIG1vcmUgdGV4dC4gQW5kIG1vcmUgdGV4dC4gKSBUag0KRVQNCkJUDQovRjEgMDAxMCBUZg0KNjkuMjUwMCA2NzYuNjU2MCBUZA0KKCBBbmQgbW9yZSB0ZXh0LiBBbmQgbW9yZSB0ZXh0LiBBbmQgbW9yZSB0ZXh0LiBBbmQgbW9yZSB0ZXh0LiBBbmQgbW9yZSApIFRqDQpFVA0KQlQNCi9GMSAwMDEwIFRmDQo2OS4yNTAwIDY2NC43MDQwIFRkDQooIHRleHQuIE9oLCBob3cgYm9yaW5nIHR5cGluZyB0aGlzIHN0dWZmLiBCdXQgbm90IGFzIGJvcmluZyBhcyB3YXRjaGluZyApIFRqDQpFVA0KQlQNCi9GMSAwMDEwIFRmDQo2OS4yNTAwIDY1Mi43NTIwIFRkDQooIHBhaW50IGRyeS4gQW5kIG1vcmUgdGV4dC4gQW5kIG1vcmUgdGV4dC4gQW5kIG1vcmUgdGV4dC4gQW5kIG1vcmUgdGV4dC4gKSBUag0KRVQNCkJUDQovRjEgMDAxMCBUZg0KNjkuMjUwMCA2NDAuODAwMCBUZA0KKCBCb3JpbmcuICBNb3JlLCBhIGxpdHRsZSBtb3JlIHRleHQuIFRoZSBlbmQsIGFuZCBqdXN0IGFzIHdlbGwuICkgVGoNCkVUDQplbmRzdHJlYW0NCmVuZG9iag0KDQo4IDAgb2JqDQpbL1BERiAvVGV4dF0NCmVuZG9iag0KDQo5IDAgb2JqDQo8PA0KL1R5cGUgL0ZvbnQNCi9TdWJ0eXBlIC9UeXBlMQ0KL05hbWUgL0YxDQovQmFzZUZvbnQgL0hlbHZldGljYQ0KL0VuY29kaW5nIC9XaW5BbnNpRW5jb2RpbmcNCj4+DQplbmRvYmoNCg0KMTAgMCBvYmoNCjw8DQovQ3JlYXRvciAoUmF2ZSBcKGh0dHA6Ly93d3cubmV2cm9uYS5jb20vcmF2ZVwpKQ0KL1Byb2R1Y2VyIChOZXZyb25hIERlc2lnbnMpDQovQ3JlYXRpb25EYXRlIChEOjIwMDYwMzAxMDcyODI2KQ0KPj4NCmVuZG9iag0KDQp4cmVmDQowIDExDQowMDAwMDAwMDAwIDY1NTM1IGYNCjAwMDAwMDAwMTkgMDAwMDAgbg0KMDAwMDAwMDA5MyAwMDAwMCBuDQowMDAwMDAwMTQ3IDAwMDAwIG4NCjAwMDAwMDAyMjIgMDAwMDAgbg0KMDAwMDAwMDM5MCAwMDAwMCBuDQowMDAwMDAxNTIyIDAwMDAwIG4NCjAwMDAwMDE2OTAgMDAwMDAgbg0KMDAwMDAwMjQyMyAwMDAwMCBuDQowMDAwMDAyNDU2IDAwMDAwIG4NCjAwMDAwMDI1NzQgMDAwMDAgbg0KDQp0cmFpbGVyDQo8PA0KL1NpemUgMTENCi9Sb290IDEgMCBSDQovSW5mbyAxMCAwIFINCj4+DQoNCnN0YXJ0eHJlZg0KMjcxNA0KJSVFT0YNCg=="
        )

    # Normal_3
    # Failed email list
    def test_normal_3(self, client: TestClient, session: Session):
        failed_mail = Mail()
        failed_mail.to_email = "failed@example.com"
        failed_mail.subject = "Failed email"
        failed_mail.text_content = "text content"
        failed_mail.html_content = "<p>html content</p>"
        failed_mail.status = MailStatus.FAILED
        session.add(failed_mail)

        pending_mail = Mail()
        pending_mail.to_email = "pending@example.com"
        pending_mail.subject = "Pending email"
        pending_mail.text_content = "text content"
        pending_mail.html_content = "<p>html content</p>"
        session.add(pending_mail)
        session.commit()

        resp = client.get(self.api_url)

        # Assertion
        assert resp.status_code == 200
        assert resp.json()["data"]["result_set"]["total"] == 1
        assert resp.json()["data"]["mails"] == [
            {
                "id": failed_mail.id,
                "status": "failed",
                "created": failed_mail.format_timestamp(failed_mail.created),
                "modified": failed_mail.format_timestamp(failed_mail.modified),
            }
        ]

    # Normal_4
    # Filter and paginate emails
    def test_normal_4(self, client: TestClient, session: Session):
        failed_mail_list: list[Mail] = []
        for i in range(3):
            mail = Mail()
            mail.to_email = f"failed{i}@example.com"
            mail.subject = "Failed email"
            mail.text_content = "text content"
            mail.html_content = "<p>html content</p>"
            mail.status = MailStatus.FAILED
            session.add(mail)
            failed_mail_list.append(mail)

        pending_mail = Mail()
        pending_mail.to_email = "pending@example.com"
        pending_mail.subject = "Pending email"
        pending_mail.text_content = "text content"
        pending_mail.html_content = "<p>html content</p>"
        session.add(pending_mail)
        session.commit()

        resp = client.get(
            self.api_url,
            params={"status": "failed", "offset": 1, "limit": 1},
        )

        # Assertion
        assert resp.status_code == 200
        assert resp.json()["data"]["result_set"] == {
            "count": 3,
            "offset": 1,
            "limit": 1,
            "total": 3,
        }
        mail = failed_mail_list[1]
        assert resp.json()["data"]["mails"] == [
            {
                "id": mail.id,
                "status": "failed",
                "created": mail.format_timestamp(mail.created),
                "modified": mail.format_timestamp(mail.modified),
            }
        ]

        resp = client.get(self.api_url, params={"status": "pending"})

        assert resp.status_code == 200
        assert resp.json()["data"]["result_set"]["total"] == 1
        assert resp.json()["data"]["mails"] == [
            {
                "id": pending_mail.id,
                "status": "pending",
                "created": pending_mail.format_timestamp(pending_mail.created),
                "modified": pending_mail.format_timestamp(pending_mail.modified),
            }
        ]

    # Normal_5
    # Resend selected failed emails
    def test_normal_5(self, client: TestClient, session: Session):
        mail_list: list[Mail] = []
        for i in range(2):
            mail = Mail()
            mail.to_email = f"failed{i}@example.com"
            mail.subject = "Failed email"
            mail.text_content = "text content"
            mail.html_content = "<p>html content</p>"
            mail.status = MailStatus.FAILED
            session.add(mail)
            mail_list.append(mail)
        session.commit()

        resp = client.post(
            "/Mail/Resend",
            json={"mail_ids": [mail.id for mail in mail_list]},
        )

        # Assertion
        assert resp.status_code == 200
        assert resp.json() == {"meta": {"code": 200, "message": "OK"}, "data": {}}

        session.rollback()
        resent_mail_list = session.scalars(select(Mail).order_by(Mail.id)).all()
        assert [mail.status for mail in resent_mail_list] == [
            MailStatus.PENDING,
            MailStatus.PENDING,
        ]

    # Normal_6
    # Multiple to_email
    def test_normal_6(self, client: TestClient, session: Session):
        params = {
            "to_emails": ["test1@example.com", "test2@example.com"],
            "subject": "Test email",
            "text_content": "text content",
            "html_content": "<p>html content</p>",
        }
        resp = client.post(self.api_url, json=params)

        # Assertion
        assert resp.status_code == 200
        assert resp.json() == {"meta": {"code": 200, "message": "OK"}, "data": {}}

        mail_list = session.scalars(select(Mail).order_by(Mail.to_email)).all()
        assert len(mail_list) == 2

        mail = mail_list[0]
        assert mail.id == 1
        assert mail.to_email == "test1@example.com"
        assert mail.subject == "Test email"
        assert mail.text_content == "text content"
        assert mail.html_content == "<p>html content</p>"

        mail = mail_list[1]
        assert mail.id == 2
        assert mail.to_email == "test2@example.com"
        assert mail.subject == "Test email"
        assert mail.text_content == "text content"
        assert mail.html_content == "<p>html content</p>"

    ####################################################################
    # Error
    ####################################################################

    # Error_1
    # Invalid Parameter
    # field required
    def test_error_1(self, client: TestClient, session: Session):
        params: dict[str, str] = {}
        resp = client.post(self.api_url, json=params)

        # Assertion
        assert resp.status_code == 400
        assert resp.json() == {
            "meta": {
                "code": 88,
                "message": "Invalid Parameter",
                "description": [
                    {
                        "input": {},
                        "loc": ["body", "to_emails"],
                        "msg": "Field required",
                        "type": "missing",
                    },
                    {
                        "input": {},
                        "loc": ["body", "subject"],
                        "msg": "Field required",
                        "type": "missing",
                    },
                ],
            }
        }

    # Error_2
    # Invalid Parameter
    def test_error_2(self, client: TestClient, session: Session):
        params = {
            "to_emails": ["invalid_email"],
            "subject": "a" * 101,
            "file_name": "test_data:*?.txt",
        }
        resp = client.post(self.api_url, json=params)

        # Assertion
        assert resp.status_code == 400
        assert resp.json() == {
            "meta": {
                "code": 88,
                "description": [
                    {
                        "ctx": {
                            "pattern": "^[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+.[a-zA-Z0-9-.]+$"
                        },
                        "input": "invalid_email",
                        "loc": ["body", "to_emails", 0],
                        "msg": "String should match pattern "
                        "'^[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+.[a-zA-Z0-9-.]+$'",
                        "type": "string_pattern_mismatch",
                    },
                    {
                        "ctx": {"max_length": 100},
                        "input": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
                        "loc": ["body", "subject"],
                        "msg": "String should have at most 100 characters",
                        "type": "string_too_long",
                    },
                    {
                        "ctx": {"error": {}},
                        "input": "test_data:*?.txt",
                        "loc": ["body", "file_name"],
                        "msg": "Value error, File name has invalid character.",
                        "type": "value_error",
                    },
                ],
                "message": "Invalid Parameter",
            }
        }

    # Error_3
    # Invalid File
    def test_error_3(self, client: TestClient, session: Session):
        params = {
            "to_emails": ["test@example.com"],
            "subject": "Test email",
            "file_name": "test_data.txt",
        }
        resp = client.post(self.api_url, json=params)

        # Assertion
        assert resp.status_code == 400
        assert resp.json() == {
            "meta": {
                "code": 88,
                "description": [
                    {
                        "ctx": {"error": {}},
                        "input": {
                            "file_name": "test_data.txt",
                            "subject": "Test email",
                            "to_emails": ["test@example.com"],
                        },
                        "loc": ["body"],
                        "msg": "Value error, File content should be posted with name.",
                        "type": "value_error",
                    }
                ],
                "message": "Invalid Parameter",
            }
        }

    # Error_4
    # To email list has same values
    def test_error_4(self, client: TestClient, session: Session):
        params = {
            "to_emails": ["test1@example.com", "test1@example.com"],
            "subject": "Test email",
            "text_content": "text content",
            "html_content": "<p>html content</p>",
        }
        resp = client.post(self.api_url, json=params)

        # Assertion
        assert resp.status_code == 400
        assert resp.json() == {
            "meta": {
                "code": 88,
                "description": [
                    {
                        "ctx": {"error": {}},
                        "input": ["test1@example.com", "test1@example.com"],
                        "loc": ["body", "to_emails"],
                        "msg": "Value error, Each to_emails should be unique value",
                        "type": "value_error",
                    }
                ],
                "message": "Invalid Parameter",
            }
        }
