#!/usr/bin/env python3
"""bMessage build/parse (MAP 1.2 section 3.1.3) for omarchy-iphone-messages. No D-Bus."""
import importlib.util
import os
import unittest
from importlib.machinery import SourceFileLoader

HERE = os.path.dirname(os.path.abspath(__file__))


def load(path, name):
    loader = SourceFileLoader(name, path)
    mod = importlib.util.module_from_spec(importlib.util.spec_from_loader(name, loader))
    loader.exec_module(mod)
    return mod


m = load(os.path.join(HERE, "..", "files", "usr", "local", "bin", "omarchy-iphone-messages"), "messages")

# Shaped like an iPhone's GetMessage answer (originator vCard, envelope with the recipient, UTF-8 body).
IPHONE_SMS = (b"BEGIN:BMSG\r\nVERSION:1.0\r\nSTATUS:UNREAD\r\nTYPE:SMS_GSM\r\nFOLDER:telecom/msg/INBOX\r\n"
              b"BEGIN:VCARD\r\nVERSION:2.1\r\nN;CHARSET=UTF-8:Ana L\xc3\xb3pez\r\nTEL:+5215512345678\r\nEND:VCARD\r\n"
              b"BEGIN:BENV\r\nBEGIN:VCARD\r\nVERSION:2.1\r\nN:\r\nTEL:+5215599999999\r\nEND:VCARD\r\n"
              b"BEGIN:BBODY\r\nCHARSET:UTF-8\r\nLENGTH:46\r\nBEGIN:MSG\r\n\xc2\xbfLlegas a las 8?\r\nOK \xf0\x9f\x91\x8d\r\n"
              b"END:MSG\r\nEND:BBODY\r\nEND:BENV\r\nEND:BMSG\r\n")


class BMessage(unittest.TestCase):
    def test_parse_iphone_sms(self):
        p = m.parse_bmessage(IPHONE_SMS)
        self.assertEqual(p["sender_name"], "Ana López")
        self.assertEqual(p["sender"], "+5215512345678")
        self.assertEqual(p["body"], "¿Llegas a las 8?\nOK 👍")
        self.assertEqual((p["status"], p["type"]), ("UNREAD", "SMS_GSM"))

    def test_build_roundtrip_and_length(self):
        b = m.build_bmessage("+5215512345678", "Sí, voy\nen camino")
        text = b.decode()
        self.assertTrue(text.startswith("BEGIN:BMSG\r\nVERSION:1.0\r\n"))
        self.assertIn("TYPE:SMS_GSM\r\n", text)
        self.assertIn("TEL:+5215512345678\r\n", text)
        start = text.index("BEGIN:MSG")
        end = text.index("END:MSG\r\n") + len("END:MSG\r\n")
        declared = int(text.split("LENGTH:")[1].split("\r\n")[0])
        self.assertEqual(declared, len(text[start:end].encode()))
        self.assertNotIn("\n", text.replace("\r\n", ""))  # CRLF everywhere
        # what we send parses as a message to that number with that body (recipient in the envelope)
        p = m.parse_bmessage(b)
        self.assertEqual(p["body"], "Sí, voy\nen camino")
        self.assertEqual(p["sender"], "")  # our own originator vCard is empty

    def test_summary(self):
        props = {"Sender": "Ana", "SenderAddress": "+52155", "Subject": "short"}
        self.assertEqual(m.message_summary(props), ("Ana (+52155)", "short"))
        self.assertEqual(m.message_summary(props, {"body": "full text"}), ("Ana (+52155)", "full text"))
        self.assertEqual(m.message_summary({}, None), ("Unknown", ""))

    def test_handle(self):
        self.assertEqual(m.handle_of("/org/bluez/obex/client/session0/message4000000000000012"),
                         "4000000000000012")


if __name__ == "__main__":
    unittest.main(verbosity=1)
