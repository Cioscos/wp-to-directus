"""WordPress MySQL access helpers (subprocess-based)."""

import json
import subprocess
from typing import List, Optional


class MySQLClient:
    def __init__(self, host: str, port: int, user: str,
                 password: str, database: str,
                 docker_service: Optional[str] = None):
        self.host = host
        self.port = int(port)
        self.user = user
        self.password = password
        self.database = database
        self.docker_service = docker_service

    def _cmd(self) -> List[str]:
        if self.docker_service:
            return [
                "docker", "compose", "exec", "-T", self.docker_service,
                "mysql",
                f"-u{self.user}", f"-p{self.password}", self.database,
                "--skip-column-names", "--batch", "--raw",
            ]
        return [
            "mysql",
            "-h", self.host, "-P", str(self.port),
            f"-u{self.user}", f"-p{self.password}", self.database,
            "--skip-column-names", "--batch", "--raw",
        ]

    def _run(self, sql: str, timeout: int = 30) -> bytes:
        r = subprocess.run(
            self._cmd(),
            input=sql.encode("utf-8"),
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            timeout=timeout,
        )
        if r.returncode != 0:
            raise RuntimeError(
                f"mysql exit {r.returncode}: {r.stderr.decode('utf-8', 'replace')[:300]}"
            )
        return r.stdout

    def query(self, sql: str) -> List[List[str]]:
        raw = self._run(sql)
        try:
            out = raw.decode("utf-8")
        except UnicodeDecodeError:
            out = raw.decode("latin-1")
        return [line.split("\t") for line in out.strip().split("\n") if line]

    def query_json(self, sql: str) -> dict:
        raw = self._run(sql)
        try:
            out = raw.decode("utf-8").strip()
        except UnicodeDecodeError:
            out = raw.decode("latin-1").strip()
        if not out:
            return {}
        try:
            return json.loads(out)
        except json.JSONDecodeError:
            return {}

    def ping(self) -> bool:
        try:
            self.query("SELECT 1;")
            return True
        except Exception:
            return False
