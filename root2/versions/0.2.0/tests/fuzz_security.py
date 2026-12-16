"""Property-based fuzzing of the security code with hostile, random input (hypothesis).
    python tests/fuzz_security.py"""
import os, sys, tempfile, time
from pathlib import Path
os.environ.setdefault("INFINITEBUILD_HOME", tempfile.mkdtemp())
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from hypothesis import given, settings, strategies as st, HealthCheck
from infinitebuild import dlp, loop, policy, websec

S = settings(max_examples=400, deadline=None, suppress_health_check=list(HealthCheck))
secretish = st.sampled_from(["AKIA" + "A" * 16, "ghp_" + "b" * 36, "sk_live_" + "c" * 24, "password=hunter222",
                             "-----BEGIN PRIVATE KEY-----", "4111 1111 1111 1111", "Bearer " + "d" * 30])


@S
@given(st.text(max_size=3000), st.lists(secretish, max_size=4), st.text(max_size=200))
def test_redact_removes_every_secret(noise, secrets, tail):
    text = noise + " " + " ".join(secrets) + " " + tail
    out = dlp.redact(text)
    for s in secrets:
        assert s not in out, (s, out[:200])
    assert not [f for f in dlp.scan(out, extra_secrets=[]) if f["kind"] != "card-number"], out[:300]


@S
@given(st.recursive(st.none() | st.booleans() | st.integers() | st.text(max_size=80),
                    lambda c: st.lists(c, max_size=5) | st.dictionaries(st.text(max_size=20), c, max_size=5), max_leaves=25))
def test_mask_never_crashes_and_hides_secret_keys(obj):
    out = policy._mask({"password": "p4ssw0rd!", "data": obj})
    assert out["password"] == "•••"


@S
@given(st.text(max_size=20000))
def test_ticket_parsing_is_fast_on_hostile_text(text):
    t0 = time.monotonic()
    loop.criteria(text)
    loop.screen_hints(text)
    loop.classify(text)
    assert time.monotonic() - t0 < 2.0


class Req:
    def __init__(self, method, path, headers):
        self.method, self.path, self.headers = method, path, headers


@S
@given(st.sampled_from(["GET", "POST", "PUT", "DELETE", "OPTIONS"]), st.text(max_size=60),
       st.dictionaries(st.sampled_from(["Host", "Origin", "Sec-Fetch-Site", "Sec-Fetch-Mode", "Upgrade"]),
                       st.text(max_size=60), max_size=5))
def test_websec_never_lets_foreign_origins_change_things(method, path, headers):
    r = Req(method, "/" + path, headers)
    why = websec.check_request(r, local_mode=True)
    origin = headers.get("Origin")
    host = headers.get("Host", "")
    if method not in ("GET", "HEAD", "OPTIONS") and origin is not None and origin.lower() not in (
            f"http://{host}".lower(), f"https://{host}".lower()):
        assert why, (method, headers)
    if websec._hostname(host) not in websec.allowed_hosts():
        assert why


@S
@given(st.text(max_size=60))
def test_ticket_ids_never_escape(tid):
    try:
        p = loop.folder(tid)
    except KeyError:
        return
    assert ".." not in str(p) and "/" not in tid


if __name__ == "__main__":
    n = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            n += 1
            print("ok  ", name)
    print(f"\nALL {n} FUZZ PROPERTIES HELD")
