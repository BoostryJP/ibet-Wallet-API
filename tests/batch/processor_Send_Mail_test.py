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

import logging
from smtplib import SMTPException
from unittest import mock
from unittest.mock import MagicMock

import pytest
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.model.db import Mail, MailStatus
from batch.processor_Send_Mail import LOG, Processor


@pytest.fixture(scope="function")
def processor():
    return Processor()


@pytest.fixture(scope="function")
def caplog(caplog: pytest.LogCaptureFixture):
    LOG = logging.getLogger("ibet_wallet_batch")
    default_log_level = LOG.level
    LOG.setLevel(logging.DEBUG)
    LOG.propagate = True
    yield caplog
    LOG.propagate = False
    LOG.setLevel(default_log_level)


@mock.patch(
    "app.model.mail.mail.SMTP_SENDER_EMAIL",
    "test@example.com",
)
@mock.patch(
    "app.model.mail.mail.SMTP_SERVER_HOST",
    "example.com",
)
@mock.patch(
    "app.model.mail.mail.SMTP_SERVER_PORT",
    587,
)
class TestProcessorSendMail:
    # Normal_1
    # No unsent email exists
    def test_normal_1(
        self, processor: Processor, session: Session, caplog: pytest.LogCaptureFixture
    ):
        # Run processor
        with (
            mock.patch("app.model.mail.mail.SMTP_SENDER_EMAIL", "sender@a.test"),
            mock.patch(
                "app.model.mail.mail.Mail.send_mail", MagicMock(side_effect=None)
            ),
        ):
            processor.process()
            session.commit()

        # Assertion
        assert 0 == caplog.record_tuples.count((LOG.name, logging.INFO, "Process end"))

    # Normal_2
    # Unsent email exists
    def test_normal_2(
        self, processor: Processor, session: Session, caplog: pytest.LogCaptureFixture
    ):
        # Prepare data
        mail = Mail()
        mail.to_email = "to@example.com"
        mail.subject = "Test mail"
        mail.text_content = "text content"
        mail.html_content = "<p>html content</p>"
        session.add(mail)
        session.commit()

        mail = Mail()
        mail.to_email = "to@example.com"
        mail.subject = "Test mail"
        mail.text_content = "text content"
        mail.html_content = "<p>html content</p>"
        mail.file_name = "test_data.pdf"
        mail.file_content = b"JVBERi0xLjMNCiXi48/TDQoNCjEgMCBvYmoNCjw8DQovVHlwZSAvQ2F0YWxvZw0KL091dGxpbmVzIDIgMCBSDQovUGFnZXMgMyAwIFINCj4+DQplbmRvYmoNCg0KMiAwIG9iag0KPDwNCi9UeXBlIC9PdXRsaW5lcw0KL0NvdW50IDANCj4+DQplbmRvYmoNCg0KMyAwIG9iag0KPDwNCi9UeXBlIC9QYWdlcw0KL0NvdW50IDINCi9LaWRzIFsgNCAwIFIgNiAwIFIgXSANCj4+DQplbmRvYmoNCg0KNCAwIG9iag0KPDwNCi9UeXBlIC9QYWdlDQovUGFyZW50IDMgMCBSDQovUmVzb3VyY2VzIDw8DQovRm9udCA8PA0KL0YxIDkgMCBSIA0KPj4NCi9Qcm9jU2V0IDggMCBSDQo+Pg0KL01lZGlhQm94IFswIDAgNjEyLjAwMDAgNzkyLjAwMDBdDQovQ29udGVudHMgNSAwIFINCj4+DQplbmRvYmoNCg0KNSAwIG9iag0KPDwgL0xlbmd0aCAxMDc0ID4+DQpzdHJlYW0NCjIgSg0KQlQNCjAgMCAwIHJnDQovRjEgMDAyNyBUZg0KNTcuMzc1MCA3MjIuMjgwMCBUZA0KKCBBIFNpbXBsZSBQREYgRmlsZSApIFRqDQpFVA0KQlQNCi9GMSAwMDEwIFRmDQo2OS4yNTAwIDY4OC42MDgwIFRkDQooIFRoaXMgaXMgYSBzbWFsbCBkZW1vbnN0cmF0aW9uIC5wZGYgZmlsZSAtICkgVGoNCkVUDQpCVA0KL0YxIDAwMTAgVGYNCjY5LjI1MDAgNjY0LjcwNDAgVGQNCigganVzdCBmb3IgdXNlIGluIHRoZSBWaXJ0dWFsIE1lY2hhbmljcyB0dXRvcmlhbHMuIE1vcmUgdGV4dC4gQW5kIG1vcmUgKSBUag0KRVQNCkJUDQovRjEgMDAxMCBUZg0KNjkuMjUwMCA2NTIuNzUyMCBUZA0KKCB0ZXh0LiBBbmQgbW9yZSB0ZXh0LiBBbmQgbW9yZSB0ZXh0LiBBbmQgbW9yZSB0ZXh0LiApIFRqDQpFVA0KQlQNCi9GMSAwMDEwIFRmDQo2OS4yNTAwIDYyOC44NDgwIFRkDQooIEFuZCBtb3JlIHRleHQuIEFuZCBtb3JlIHRleHQuIEFuZCBtb3JlIHRleHQuIEFuZCBtb3JlIHRleHQuIEFuZCBtb3JlICkgVGoNCkVUDQpCVA0KL0YxIDAwMTAgVGYNCjY5LjI1MDAgNjE2Ljg5NjAgVGQNCiggdGV4dC4gQW5kIG1vcmUgdGV4dC4gQm9yaW5nLCB6enp6ei4gQW5kIG1vcmUgdGV4dC4gQW5kIG1vcmUgdGV4dC4gQW5kICkgVGoNCkVUDQpCVA0KL0YxIDAwMTAgVGYNCjY5LjI1MDAgNjA0Ljk0NDAgVGQNCiggbW9yZSB0ZXh0LiBBbmQgbW9yZSB0ZXh0LiBBbmQgbW9yZSB0ZXh0LiBBbmQgbW9yZSB0ZXh0LiBBbmQgbW9yZSB0ZXh0LiApIFRqDQpFVA0KQlQNCi9GMSAwMDEwIFRmDQo2OS4yNTAwIDU5Mi45OTIwIFRkDQooIEFuZCBtb3JlIHRleHQuIEFuZCBtb3JlIHRleHQuICkgVGoNCkVUDQpCVA0KL0YxIDAwMTAgVGYNCjY5LjI1MDAgNTY5LjA4ODAgVGQNCiggQW5kIG1vcmUgdGV4dC4gQW5kIG1vcmUgdGV4dC4gQW5kIG1vcmUgdGV4dC4gQW5kIG1vcmUgdGV4dC4gQW5kIG1vcmUgKSBUag0KRVQNCkJUDQovRjEgMDAxMCBUZg0KNjkuMjUwMCA1NTcuMTM2MCBUZA0KKCB0ZXh0LiBBbmQgbW9yZSB0ZXh0LiBBbmQgbW9yZSB0ZXh0LiBFdmVuIG1vcmUuIENvbnRpbnVlZCBvbiBwYWdlIDIgLi4uKSBUag0KRVQNCmVuZHN0cmVhbQ0KZW5kb2JqDQoNCjYgMCBvYmoNCjw8DQovVHlwZSAvUGFnZQ0KL1BhcmVudCAzIDAgUg0KL1Jlc291cmNlcyA8PA0KL0ZvbnQgPDwNCi9GMSA5IDAgUiANCj4+DQovUHJvY1NldCA4IDAgUg0KPj4NCi9NZWRpYUJveCBbMCAwIDYxMi4wMDAwIDc5Mi4wMDAwXQ0KL0NvbnRlbnRzIDcgMCBSDQo+Pg0KZW5kb2JqDQoNCjcgMCBvYmoNCjw8IC9MZW5ndGggNjc2ID4+DQpzdHJlYW0NCjIgSg0KQlQNCjAgMCAwIHJnDQovRjEgMDAyNyBUZg0KNTcuMzc1MCA3MjIuMjgwMCBUZA0KKCBTaW1wbGUgUERGIEZpbGUgMiApIFRqDQpFVA0KQlQNCi9GMSAwMDEwIFRmDQo2OS4yNTAwIDY4OC42MDgwIFRkDQooIC4uLmNvbnRpbnVlZCBmcm9tIHBhZ2UgMS4gWWV0IG1vcmUgdGV4dC4gQW5kIG1vcmUgdGV4dC4gQW5kIG1vcmUgdGV4dC4gKSBUag0KRVQNCkJUDQovRjEgMDAxMCBUZg0KNjkuMjUwMCA2NzYuNjU2MCBUZA0KKCBBbmQgbW9yZSB0ZXh0LiBBbmQgbW9yZSB0ZXh0LiBBbmQgbW9yZSB0ZXh0LiBBbmQgbW9yZSB0ZXh0LiBBbmQgbW9yZSApIFRqDQpFVA0KQlQNCi9GMSAwMDEwIFRmDQo2OS4yNTAwIDY2NC43MDQwIFRkDQooIHRleHQuIE9oLCBob3cgYm9yaW5nIHR5cGluZyB0aGlzIHN0dWZmLiBCdXQgbm90IGFzIGJvcmluZyBhcyB3YXRjaGluZyApIFRqDQpFVA0KQlQNCi9GMSAwMDEwIFRmDQo2OS4yNTAwIDY1Mi43NTIwIFRkDQooIHBhaW50IGRyeS4gQW5kIG1vcmUgdGV4dC4gQW5kIG1vcmUgdGV4dC4gQW5kIG1vcmUgdGV4dC4gQW5kIG1vcmUgdGV4dC4gKSBUag0KRVQNCkJUDQovRjEgMDAxMCBUZg0KNjkuMjUwMCA2NDAuODAwMCBUZA0KKCBCb3JpbmcuICBNb3JlLCBhIGxpdHRsZSBtb3JlIHRleHQuIFRoZSBlbmQsIGFuZCBqdXN0IGFzIHdlbGwuICkgVGoNCkVUDQplbmRzdHJlYW0NCmVuZG9iag0KDQo4IDAgb2JqDQpbL1BERiAvVGV4dF0NCmVuZG9iag0KDQo5IDAgb2JqDQo8PA0KL1R5cGUgL0ZvbnQNCi9TdWJ0eXBlIC9UeXBlMQ0KL05hbWUgL0YxDQovQmFzZUZvbnQgL0hlbHZldGljYQ0KL0VuY29kaW5nIC9XaW5BbnNpRW5jb2RpbmcNCj4+DQplbmRvYmoNCg0KMTAgMCBvYmoNCjw8DQovQ3JlYXRvciAoUmF2ZSBcKGh0dHA6Ly93d3cubmV2cm9uYS5jb20vcmF2ZVwpKQ0KL1Byb2R1Y2VyIChOZXZyb25hIERlc2lnbnMpDQovQ3JlYXRpb25EYXRlIChEOjIwMDYwMzAxMDcyODI2KQ0KPj4NCmVuZG9iag0KDQp4cmVmDQowIDExDQowMDAwMDAwMDAwIDY1NTM1IGYNCjAwMDAwMDAwMTkgMDAwMDAgbg0KMDAwMDAwMDA5MyAwMDAwMCBuDQowMDAwMDAwMTQ3IDAwMDAwIG4NCjAwMDAwMDAyMjIgMDAwMDAgbg0KMDAwMDAwMDM5MCAwMDAwMCBuDQowMDAwMDAxNTIyIDAwMDAwIG4NCjAwMDAwMDE2OTAgMDAwMDAgbg0KMDAwMDAwMjQyMyAwMDAwMCBuDQowMDAwMDAyNDU2IDAwMDAwIG4NCjAwMDAwMDI1NzQgMDAwMDAgbg0KDQp0cmFpbGVyDQo8PA0KL1NpemUgMTENCi9Sb290IDEgMCBSDQovSW5mbyAxMCAwIFINCj4+DQoNCnN0YXJ0eHJlZg0KMjcxNA0KJSVFT0YNCg=="
        session.add(mail)
        session.commit()

        # Run processor
        with (
            mock.patch("app.model.mail.mail.SMTP_SENDER_EMAIL", "sender@a.test"),
            mock.patch(
                "app.model.mail.mail.Mail.send_mail", MagicMock(side_effect=None)
            ),
        ):
            processor.process()
            session.commit()

        # Assertion
        assert len(session.scalars(select(Mail)).all()) == 0

        assert 1 == caplog.record_tuples.count((LOG.name, logging.INFO, "Process end"))

    # Normal_3
    # ALLOWED_EMAIL_DESTINATION_DOMAIN_LIST
    # - Not send emails if the domain is not allowed
    @mock.patch("app.config.ALLOWED_EMAIL_DESTINATION_DOMAIN_LIST", ["example.net"])
    def test_normal_3(
        self, processor: Processor, session: Session, caplog: pytest.LogCaptureFixture
    ):
        # Prepare data
        mail = Mail()
        mail.to_email = "to@example.com"
        mail.subject = "Test mail"
        mail.text_content = "text content"
        mail.html_content = "<p>html content</p>"
        session.add(mail)
        session.commit()

        # Run processor
        processor.process()
        session.commit()

        # Assertion
        assert len(session.scalars(select(Mail)).all()) == 0

        assert 1 == caplog.record_tuples.count(
            (
                LOG.name,
                25,
                "Destination address is not allowed to send: id=1",
            )
        )

        assert 1 == caplog.record_tuples.count((LOG.name, logging.INFO, "Process end"))

    # Normal_4
    # DISALLOWED_DESTINATION_EMAIL_ADDRESS_REGEX
    # - Not send emails if the destination address is not allowed
    @mock.patch(
        "app.config.DISALLOWED_DESTINATION_EMAIL_ADDRESS_REGEX",
        "^[a-zA-Z0-9_.+-]+@example.com",
    )
    def test_normal_4(
        self, processor: Processor, session: Session, caplog: pytest.LogCaptureFixture
    ):
        # Prepare data
        mail = Mail()
        mail.to_email = "to@example.com"
        mail.subject = "Test mail"
        mail.text_content = "text content"
        mail.html_content = "<p>html content</p>"
        session.add(mail)
        session.commit()

        # Run processor
        processor.process()
        session.commit()

        # Assertion
        assert len(session.scalars(select(Mail)).all()) == 0

        assert 1 == caplog.record_tuples.count(
            (
                LOG.name,
                25,
                "Destination address is not allowed to send: id=1",
            )
        )

        assert 1 == caplog.record_tuples.count((LOG.name, logging.INFO, "Process end"))

    # Normal_5
    # SMTPException -> retain as failed
    def test_normal_5(
        self, processor: Processor, session: Session, caplog: pytest.LogCaptureFixture
    ):
        # Prepare data
        mail = Mail()
        mail.to_email = "to@example.com"
        mail.subject = "Test mail"
        mail.text_content = "text content"
        mail.html_content = "<p>html content</p>"
        session.add(mail)
        session.commit()

        # Run processor
        with (
            mock.patch(
                "app.model.mail.mail.Mail.send_mail",
                MagicMock(side_effect=SMTPException("smtp auth failed")),
            ),
            mock.patch("app.model.mail.mail.SMTP_SENDER_EMAIL", "sender@a.test"),
        ):
            processor.process()
            session.commit()

        # Assertion
        mail_list = session.scalars(select(Mail)).all()
        assert len(mail_list) == 1
        assert mail_list[0].status == MailStatus.FAILED

        # Failed emails are not retried automatically.
        with mock.patch(
            "app.model.mail.mail.Mail.send_mail",
            MagicMock(side_effect=None),
        ) as send_mail_mock:
            processor.process()
        send_mail_mock.assert_not_called()

        error_logs = [
            record
            for record in caplog.records
            if record.name == LOG.name
            and record.levelno == logging.ERROR
            and record.message == "Could not send email: id=1"
        ]
        assert 1 == len(error_logs)

        exc_info = error_logs[0].exc_info
        assert isinstance(exc_info, tuple)
        assert SMTPException is exc_info[0]

        assert 1 == caplog.record_tuples.count((LOG.name, logging.INFO, "Process end"))

    # Normal_6
    # SMTP_POLICY setting
    @pytest.mark.parametrize(
        "policy",
        ["", "SMTPUTF8", "HTTP"],
    )
    def test_normal_6(
        self,
        policy: str,
        processor: Processor,
        session: Session,
        caplog: pytest.LogCaptureFixture,
        monkeypatch: pytest.MonkeyPatch,
    ):
        # Prepare data
        mail = Mail()
        mail.to_email = "to@example.com"
        mail.subject = "Test mail"
        mail.text_content = "text content"
        mail.html_content = "<p>html content</p>"
        session.add(mail)
        session.commit()

        # Run processor
        with (
            mock.patch("app.model.mail.mail.SMTP_SENDER_EMAIL", "sender@a.test"),
            mock.patch(
                "app.model.mail.mail.Mail.send_mail", MagicMock(side_effect=None)
            ),
        ):
            monkeypatch.setenv("SMTP_POLICY", policy)
            processor.process()
            session.commit()

        # Assertion
        assert len(session.scalars(select(Mail)).all()) == 0

        assert 1 == caplog.record_tuples.count((LOG.name, logging.INFO, "Process end"))

    ###########################################################################
    # Error
    ###########################################################################

    # Error_1
    # SQLAlchemyError
    def test_error_1(
        self, processor: Processor, session: Session, caplog: pytest.LogCaptureFixture
    ):
        # Prepare data
        mail = Mail()
        mail.to_email = "to@example.com"
        mail.subject = "Test mail"
        mail.text_content = "text content"
        mail.html_content = "<p>html content</p>"
        session.add(mail)
        session.commit()

        # Run processor
        with (
            mock.patch("app.model.mail.mail.Mail.send_mail", return_value=None),
            mock.patch("app.model.mail.mail.SMTP_SENDER_EMAIL", "sender@a.test"),
            mock.patch.object(Session, "commit", side_effect=SQLAlchemyError()),
            pytest.raises(SQLAlchemyError),
        ):
            processor.process()

        # Assertion
        assert len(session.scalars(select(Mail)).all()) == 1

        assert 0 == caplog.record_tuples.count((LOG.name, logging.INFO, "Process end"))
