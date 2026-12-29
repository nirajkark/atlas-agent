"""Tests for `tdaq_server_core.sanitization` (Stage 3A deterministic redaction & Unicode scrubbing)."""

from __future__ import annotations

import copy

import pytest

from tdaq_contracts import Caveat, Instant, ProvenanceEnvelope, check_envelope
from tdaq_server_core.sanitization import (
    REDACTED,
    REDACTED_FIELD,
    REDACTED_PRIVATE_KEY,
    is_sensitive_key,
    sanitize_payload,
    scrub_text,
)


class TestSensitiveKeyDetection:
    @pytest.mark.parametrize(
        "key",
        [
            "environment",
            "ENVIRONMENT",
            "env_vars",
            "credentials",
            "credential",
            "cookie",
            "cookies",
            "Authorization",
            "private_key",
            "access_key",
            "secret_key",
            "session_token",
            "auth_token",
            "bearer_token",
            "api_key",
            "apikey",
            "API-Key",
            "X-API-Key",
            "passwd",
            "password",
            "secret",
            "token",
            "db_password",
            "pbeast_passwd",
            "client_secret",
            "oauth_token",
            "aigw_api_key",
            "service_apikey",
            "ssh_private_key",
            "kerberos_credential",
            "ldap_credentials",
            "proxy_auth",
            "Set-Cookie",
        ],
    )
    def test_sensitive_keys_detected(self, key: str):
        assert is_sensitive_key(key) is True

    @pytest.mark.parametrize(
        "key",
        [
            "available",
            "reason",
            "detail",
            "state",
            "partition",
            "source",
            "series",
            "caveats",
            "not_answered",
            "errorReasons",
            "transitionTime",
            "recording_enabled",
            "ready4physics",
            "tokens",
            "token_count",
            "tokenizer",
            "public_key",
            "author",
            "authorities",
            "values",
            "run_number",
            "",
        ],
    )
    def test_legitimate_tdaq_keys_not_flagged(self, key: str):
        assert is_sensitive_key(key) is False


class TestSensitiveKeyRedaction:
    def test_nested_dicts_and_lists_redacted_recursively(self):
        payload = {
            "available": True,
            "partition": "ATLAS",
            "environment": {"PATH": "/usr/bin", "AIGW_API_KEY": "sk-abc12345678901234567890"},
            "ENV_VARS": ["A=1", "B=2"],
            "nested": {
                "Authorization": "Bearer supersecret",
                "Cookie": "sid=xyz",
                "db_password": "hunter2",
                "service_token": "tok_12345",
                "pbeast_api_key": "k-999",
                "ok_field": "RUNNING",
            },
            "items": [
                {"name": "app-1", "client_secret": "s1", "state": "UP"},
                {"name": "app-2", "proxy_auth": "user:pass", "state": "DOWN"},
            ],
        }

        out = sanitize_payload(payload)
        assert out["available"] is True
        assert out["partition"] == "ATLAS"
        assert out["environment"] == REDACTED_FIELD
        assert out["ENV_VARS"] == REDACTED_FIELD
        assert out["nested"] == {
            "Authorization": REDACTED_FIELD,
            "Cookie": REDACTED_FIELD,
            "db_password": REDACTED_FIELD,
            "service_token": REDACTED_FIELD,
            "pbeast_api_key": REDACTED_FIELD,
            "ok_field": "RUNNING",
        }
        assert out["items"] == [
            {"name": "app-1", "client_secret": REDACTED_FIELD, "state": "UP"},
            {"name": "app-2", "proxy_auth": REDACTED_FIELD, "state": "DOWN"},
        ]


class TestValueLevelCredentialScrubbing:
    def test_url_userinfo_redacted_standalone_and_inline(self):
        assert (
            scrub_text("https://alice:s3cr3t@webis.cern.ch:8443/info/ATLAS")
            == "https://webis.cern.ch:8443/info/ATLAS"
        )
        assert (
            scrub_text("GET http://bob:p@ss@pbeast.cern.ch/api?x=1 failed")
            == "GET http://pbeast.cern.ch/api?x=1 failed"
        )
        # Non-userinfo '@' in path/query is preserved.
        assert (
            scrub_text("https://webis.cern.ch/users/alice@cern.ch?contact=bob@cern.ch")
            == "https://webis.cern.ch/users/alice@cern.ch?contact=bob@cern.ch"
        )

    def test_bearer_and_basic_headers_redacted_without_corrupting_english(self):
        assert scrub_text("Authorization: Bearer abcdef123456") == f"Authorization: Bearer {REDACTED}"
        assert (
            scrub_text("Authorization: Basic dXNlcjpwYXNz")
            == f"Authorization: Basic {REDACTED}"
        )
        assert scrub_text("header Basic dXNlcjpwYXNz sent") == f"header Basic {REDACTED} sent"
        # Plain English words after "Basic" must not be redacted.
        assert scrub_text("Basic status check passed") == "Basic status check passed"
        assert scrub_text("Basic Mode active") == "Basic Mode active"

    def test_pem_private_key_block_redacted(self):
        pem = (
            "prefix\n"
            "-----BEGIN RSA PRIVATE KEY-----\n"
            "MIIEpAIBAAKCAQEAt0secretdata\n"
            "morekeybytes==\n"
            "-----END RSA PRIVATE KEY-----\n"
            "suffix"
        )
        assert scrub_text(pem) == f"prefix\n{REDACTED_PRIVATE_KEY}\nsuffix"

    def test_jwt_and_known_token_prefixes_redacted(self):
        jwt = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U"
        samples = [
            f"jwt={jwt}",
            "ghp_1234567890abcdef1234567890abcdef1234",
            "gho_abcdef1234567890",
            "github_pat_11ABCDEFG_0123456789abcdef",
            "glpat-abcDEF1234567890",
            "xoxb-1234567890-abcdef1234",
            "xoxp-9876543210-zyxwvu9876",
            "AKIAIOSFODNN7EXAMPLE",
            "sk-1234567890abcdefghij123456",
            "sk-proj-1234567890abcdefghij123456",
        ]
        for sample in samples:
            scrubbed = scrub_text(f"leaked {sample} here")
            assert sample not in scrubbed
            assert REDACTED in scrubbed

    def test_inline_key_value_secret_assignments_redacted(self):
        log_line = (
            "cfg PASSWORD=hunter2 PASSWD=abc API_KEY=k123 "
            'AIGW_API_KEY="my key" SECRET=top TOKEN=xyz999 ACCESS_KEY=ak000 '
            "STATE=RUNNING PARTITION=ATLAS"
        )
        out = scrub_text(log_line)
        assert f"PASSWORD={REDACTED}" in out
        assert f"PASSWD={REDACTED}" in out
        assert f"API_KEY={REDACTED}" in out
        assert f"AIGW_API_KEY={REDACTED}" in out
        assert f"SECRET={REDACTED}" in out
        assert f"TOKEN={REDACTED}" in out
        assert f"ACCESS_KEY={REDACTED}" in out
        assert "hunter2" not in out
        assert "my key" not in out
        assert "STATE=RUNNING" in out
        assert "PARTITION=ATLAS" in out

    def test_cli_credential_flags_redacted_and_tdaq_short_flags_preserved(self):
        cmd = (
            "daq_app -p ATLAS -s RunCtrl -t 10 -m HLT -w 5 "
            "--token=tok_abc --password secretpass --passwd=pw123 "
            "--secret=sec9 --api-key=ak1 --apikey ak2"
        )
        out = scrub_text(cmd)
        assert "-p ATLAS -s RunCtrl -t 10 -m HLT -w 5" in out
        assert f"--token={REDACTED}" in out
        assert f"--password {REDACTED}" in out
        assert f"--passwd={REDACTED}" in out
        assert f"--secret={REDACTED}" in out
        assert f"--api-key={REDACTED}" in out
        assert f"--apikey {REDACTED}" in out
        for leaked in ("tok_abc", "secretpass", "pw123", "sec9", "ak1", "ak2"):
            assert leaked not in out

    def test_cli_argv_list_redacts_flag_values_but_preserves_short_flags(self):
        argv = [
            "rc_sender",
            "-p",
            "ATLAS",
            "-s",
            "RunCtrl",
            "-t",
            "30",
            "-m",
            "HLT",
            "-w",
            "1",
            "--token",
            "my_secret_token",
            "--password",
            "hunter2",
            "--api-key=key_val",
        ]
        out = sanitize_payload({"argv": argv})
        assert out["argv"] == [
            "rc_sender",
            "-p",
            "ATLAS",
            "-s",
            "RunCtrl",
            "-t",
            "30",
            "-m",
            "HLT",
            "-w",
            "1",
            "--token",
            REDACTED,
            "--password",
            REDACTED,
            f"--api-key={REDACTED}",
        ]


class TestTelemetryUnicodeScrubbing:
    def test_strips_bidi_tag_block_zero_width_and_control_chars(self):
        dirty = (
            "RUN\u202eNING\u202c"
            "\u2066iso\u2069\u200e\u200f\u061c"
            "\U000e0041\U000e0042\U000e007f"
            "\u200b\u200c\u200d\u2060\ufeff"
            "\x00\x01\x07\x0b\x0c\x1b\x7f\x80\x85\x9f"
            "ok\tval\nline2\r\n"
        )
        assert scrub_text(dirty) == "RUNNINGisook\tval\nline2\r\n"

    def test_invisible_chars_cannot_evade_credential_scrubbing(self):
        smuggled = "Be\u200barer\u200c supersecret123"
        assert scrub_text(smuggled) == f"Bearer {REDACTED}"


class TestRegressionsAndImmutability:
    def test_tdaq_telemetry_and_provenance_envelope_uncorrupted(self):
        envelope = ProvenanceEnvelope(
            available=True,
            source="http://webis.cern.ch:8080/info/current/ATLAS/is/RunCtrl",
            time=Instant(
                cern_local="2025-10-20 08:00:00 CEST",
                utc="2025-10-20 06:00:00 UTC",
            ),
            caveats=[
                Caveat(
                    kind="telemetry",
                    why="Basic check ok; latency 12.5 ± 0.3 µs at 21.4 °C (50 Ω)",
                )
            ],
            not_answered=[],
        ).model_dump()
        payload = {
            **envelope,
            "partition": "ATLAS",
            "timestamp": "2025-10-20 08:00:00 CEST",
            "cmdline": "daq_rc -p ATLAS -s RunCtrl -t 5 -m DF -w 2",
            "run_number": 489123,
            "rate_hz": 1542.75,
            "recording_enabled": True,
            "ready4physics": False,
            "errorReasons": [],
            "transitionTime": None,
            "metrics": {"jitter": "±0.4 µs", "temp": "23.1 °C", "impedance": "50 Ω"},
        }
        snapshot = copy.deepcopy(payload)
        sanitized = sanitize_payload(payload)
        assert sanitized == snapshot
        check_envelope(sanitized)

    def test_non_mutating_and_preserves_scalar_primitives(self):
        original = {
            "password": "secret",
            "nested": {"msg": "Bearer tok12345", "count": 42, "ratio": 3.14, "ok": True, "empty": None},
            "args": ["--token", "abc", "-p", "ATLAS"],
        }
        before = copy.deepcopy(original)
        out = sanitize_payload(original)

        assert original == before
        assert out is not original
        assert out["nested"] is not original["nested"]
        assert out["args"] is not original["args"]
        assert out["nested"]["count"] == 42 and type(out["nested"]["count"]) is int
        assert out["nested"]["ratio"] == 3.14 and type(out["nested"]["ratio"]) is float
        assert out["nested"]["ok"] is True and type(out["nested"]["ok"]) is bool
        assert out["nested"]["empty"] is None
