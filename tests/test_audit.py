import json
import os
import stat
import sys

import pytest

from parachute.audit import AuditLog, text_view, verify


def mk(tmp_path, mode="hash"):
    return AuditLog(tmp_path / "a" / "log.jsonl", mode)


def test_chain_verifies_and_head_matches(tmp_path):
    a = mk(tmp_path)
    for i in range(5):
        a.append("evt", i=i)
    ok, n, msg = verify(a.path, a.head)
    assert (ok, n) == (True, 5), msg


def test_edit_delete_reorder_insert_are_detected(tmp_path):
    a = mk(tmp_path)
    for i in range(6):
        a.append("evt", i=i)
    lines = a.path.read_text().splitlines()

    def check(new_lines):
        a.path.write_text("\n".join(new_lines) + "\n")
        return verify(a.path)

    edited = list(lines)
    r = json.loads(edited[2]); r["data"]["i"] = 99; edited[2] = json.dumps(r, sort_keys=True)
    ok, _, msg = check(edited)
    assert not ok
    assert "modified" in msg
    for name, mutated in [("deleting a middle record", lines[:2] + lines[3:]),
                          ("reordering", lines[:2] + [lines[3], lines[2]] + lines[4:]),
                          ("duplicate insert", lines[:3] + [lines[1]] + lines[3:])]:
        ok, _, msg = check(mutated)
        assert not ok and "chain broken" in msg, f"{name}: {msg}"


def test_tail_truncation_needs_the_head_hash(tmp_path):
    a = mk(tmp_path)
    for i in range(4):
        a.append("evt", i=i)
    head = a.head
    a.path.write_text("\n".join(a.path.read_text().splitlines()[:3]) + "\n")
    assert verify(a.path)[0], "a bare chain cannot see tail truncation"
    ok, _, msg = verify(a.path, head)
    assert not ok and "truncated" in msg


def test_typed_text_is_not_stored_by_default(tmp_path):
    a = mk(tmp_path)
    a.append("x", text=text_view("my password is hunter2", "hash"))
    assert "hunter2" not in a.path.read_text()
    assert text_view("abc", "none") == {"len": 3}
    assert "text" not in text_view("abc", "hash")


def test_redacted_mode_scrubs_secrets(tmp_path):
    v = text_view("token sk-abcdefghijklmnopqrstuvwxyz and more", "redacted")
    assert "sk-abc" not in v["text"] and "[redacted]" in v["text"]


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permission bits do not exist on Windows; the file sits in the user profile, which is private by its ACL")
def test_file_and_dir_permissions(tmp_path):
    a = mk(tmp_path)
    a.append("x")
    assert stat.S_IMODE(os.stat(a.path).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(a.path.parent).st_mode) == 0o700


def test_empty_or_garbage_log_fails(tmp_path):
    p = tmp_path / "e.jsonl"
    p.write_text("")
    assert not verify(p)[0]
    p.write_text("not json\n")
    assert not verify(p)[0]
