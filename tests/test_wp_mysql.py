import unittest
from unittest.mock import patch, MagicMock
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
from lib.wp_mysql import MySQLClient


class MySQLClientTests(unittest.TestCase):
    def setUp(self):
        self.client = MySQLClient(
            host="localhost", port=3307,
            user="wp", password="pw", database="wp",
        )

    @patch("subprocess.run")
    def test_query_returns_rows_split_by_tab(self, m_run):
        m_run.return_value = MagicMock(
            returncode=0,
            stdout=b"1\tfoo\n2\tbar\n",
            stderr=b"",
        )
        rows = self.client.query("SELECT id, name FROM t")
        self.assertEqual(rows, [["1", "foo"], ["2", "bar"]])

    @patch("subprocess.run")
    def test_query_json_decodes(self, m_run):
        m_run.return_value = MagicMock(
            returncode=0,
            stdout=b'{"c":"hello\\nworld"}\n',
            stderr=b"",
        )
        obj = self.client.query_json("SELECT JSON_OBJECT('c', x) FROM t LIMIT 1")
        self.assertEqual(obj["c"], "hello\nworld")

    @patch("subprocess.run")
    def test_query_uses_batch_raw_flags(self, m_run):
        m_run.return_value = MagicMock(returncode=0, stdout=b"", stderr=b"")
        self.client.query("SELECT 1")
        args = m_run.call_args[0][0]
        self.assertIn("--batch", args)
        self.assertIn("--raw", args)
        self.assertIn("--skip-column-names", args)


if __name__ == "__main__":
    unittest.main()
